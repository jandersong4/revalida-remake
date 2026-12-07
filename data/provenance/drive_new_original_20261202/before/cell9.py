def atomic_write(path, write):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.",
                                     suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
    try:
        write(temp)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, value):
    atomic_write(path, lambda temp: temp.write_text(
        json.dumps(value, indent=2) + "\n", encoding="utf-8"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def output_path(folder, version):
    return folder / f"{folder.name}_{version}.xlsx"


def check_destination(folder, model_id):
    identity = folder / "model_identity.json"
    if identity.exists() and read_json(identity)["model_id"] != model_id:
        raise ValueError(f"Colisão de IDs completos na pasta {folder}.")
    for path in folder.glob("*.json"):
        if path.name in {"model_identity.json", "local_campaign.json"}:
            continue
        registry = read_json(path)
        if "model" in registry:
            recorded = registry["model"]
            if "/" not in recorded and registry.get("provider"):
                recorded = f"{registry['provider']}/{recorded}"
            if recorded != model_id:
                raise ValueError(f"Colisão de IDs completos em {path}.")
    if not (folder / "local_campaign.json").exists():
        occupied = [path for version, _ in VERSIONS
                    for path in folder.glob(f"{folder.name}_{version}*.xlsx")
                    if path.stem == f"{folder.name}_{version}"
                    or path.stem.startswith(f"{folder.name}_{version}__")]
        if occupied or (folder / "attempts").exists():
            raise FileExistsError(f"Resultados ou tentativas sem campanha local em {folder}.")


def prepare(root, model_id):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*", model_id):
        raise ValueError("Preencha MODEL_ID com o ID Hugging Face organização/checkpoint.")
    exams, inputs = read_exams(root)
    results = root / "results"
    if not results.is_dir():
        raise FileNotFoundError(f"Pasta de resultados não encontrada: {results}")
    with tempfile.NamedTemporaryFile(dir=results) as probe:
        probe.write(b"ok")
        probe.flush()
        probe.seek(0)
        if probe.read() != b"ok":
            raise OSError(f"Falha de leitura/escrita em {results}.")
    folder = results / model_id.rsplit("/", 1)[-1].lower()
    check_destination(folder, model_id)
    return folder, exams, inputs


def read_saved(path, version, rows):
    if not path.exists():
        return {}
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook["Questions"]
        source = iter(sheet.values)
        header = next(source)
        if tuple(header) != OUTPUT_COLUMNS:
            raise ValueError(f"{path}: colunas de resultado incompatíveis.")
        expected = {row[0]: row for row in rows}
        saved = {}
        seen = set()
        for values in source:
            qid = values[0]
            if qid not in expected or qid in seen:
                raise ValueError(f"{path}: ID removido ou duplicado: {qid}.")
            seen.add(qid)
            row = expected[qid]
            saved_identity = (values[0], str(values[1]), *values[2:6])
            current_identity = (row[0], str(row[1]), *row[2:6])
            if saved_identity != current_identity or values[8] != version:
                raise ValueError(f"{path}: item existente mudou: {qid}.")
            answer, justification = values[6:8]
            if answer is None and justification is None:
                continue
            if (answer not in LETTERS[version] or not isinstance(justification, str)
                    or not justification.strip()):
                raise ValueError(f"{path}: resposta existente inválida em {qid}.")
            saved[qid] = (answer, justification)
        return saved
    finally:
        workbook.close()


def snapshot_expansion(folder, manifest_path, versions):
    copies = []
    for source in [manifest_path, *(output_path(folder, version) for version in versions)]:
        if not source.is_file():
            continue
        payload = source.read_bytes()
        digest = sha256(payload)
        backup = (folder.parent.parent / "provenance" / "answers_incremental"
                  / folder.name / digest / source.name)
        if not backup.exists():
            atomic_write(backup, lambda temp: temp.write_bytes(payload))
        if sha256(backup.read_bytes()) != digest:
            raise ValueError(f"Cópia de proveniência divergente: {backup}.")
        copies.append({"source": str(source), "snapshot": str(backup), "sha256": digest})
    return copies


def get_manifest(folder, config, inputs, exams, run_id):
    path = folder / "local_campaign.json"
    check_destination(folder, config["model"])
    if path.exists():
        manifest = read_json(path)
        old_config = manifest["config"]
        immutable = ("model", "requested_revision", "chat_template_options",
                     "generation_config")
        if any(old_config.get(key) != config.get(key) for key in immutable):
            raise ValueError("Modelo, revisão solicitada ou parâmetros de inferência mudaram.")
        hardware_options = {
            "dtype", "max_model_len", "gpu_memory_utilization", "max_num_seqs",
            "max_num_batched_tokens", "enable_chunked_prefill", "enforce_eager",
            "compilation_config",
        }
        previous_engine = {k: v for k, v in old_config["engine"].items() if k not in hardware_options}
        current_engine = {k: v for k, v in config["engine"].items() if k not in hardware_options}
        if previous_engine != current_engine:
            raise ValueError("Parâmetros do motor fora do perfil de GPU mudaram.")
        if old_config["revision"] != config["revision"]:
            raise ValueError("Commit do checkpoint mudou.")
        if set(manifest["inputs"]) != set(inputs):
            raise ValueError("Seleção de versões mudou na campanha existente.")
        expanded = []
        for version, current in inputs.items():
            previous = manifest["inputs"][version]
            old_items = {item["question ID"]: item for item in previous["items"]}
            new_items = {item["question ID"]: item for item in current["items"]}
            if not old_items.keys() <= new_items.keys():
                raise ValueError(f"{version}: uma questão antiga foi removida.")
            for qid, item in old_items.items():
                new_item = new_items[qid]
                if (str(item["Revalida ID"]) != str(new_item["Revalida ID"])
                        or item["prompt_sha256"] != new_item["prompt_sha256"]):
                    raise ValueError(f"{version}: prompt ou ID alterado em {qid}.")
            destination = output_path(folder, version)
            if destination.exists():
                read_saved(destination, version, exams[version])
            else:
                load_history(folder, version, current["items"])
            if previous["sha256"] != current["sha256"]:
                expanded.append(version)
        if expanded:
            copies = snapshot_expansion(folder, path, expanded)
            manifest.setdefault("input_expansions", []).append({
                "timestamp": now(), "versions": expanded, "snapshots": copies,
                "previous_inputs": {v: manifest["inputs"][v]["sha256"] for v in expanded},
            })
            for version in expanded:
                manifest["versions"][version].update(closed=False, state="entrada atualizada")
        manifest.setdefault("executions", []).append({
            "started_at": now(), "run_id": run_id, "config": config, "input_hashes":
            {version: item["sha256"] for version, item in inputs.items()},
        })
        manifest["inputs"] = inputs
        write_json(path, manifest)
        return manifest
    write_json(folder / "model_identity.json", {"model_id": config["model"]})
    manifest = {
        "created_at": now(), "config": config, "inputs": inputs,
        "executions": [{"started_at": now(), "run_id": run_id, "config": config,
                        "input_hashes": {v: x["sha256"] for v, x in inputs.items()}}],
        "versions": {version: {"closed": False, "state": "não executada",
                              "destination": str(output_path(folder, version))}
                     for version in inputs},
    }
    write_json(path, manifest)
    return manifest


def save_workbook(path, version, rows, accepted):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Questions"
    sheet.append(OUTPUT_COLUMNS)
    for row in rows:
        answer, justification = accepted.get(row[0], (None, None))
        sheet.append((*row[:6], answer, justification, version, row[6]))
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    try:
        atomic_write(path, workbook.save)
    finally:
        workbook.close()


def load_history(folder, version, items):
    history = {item["question ID"]: [] for item in items}
    for item in items:
        qid = item["question ID"]
        paths = (folder / "attempts" / version / qid).glob("*.json")
        for path in sorted(paths, key=lambda p: int(p.stem)):
            record = read_json(path)
            number = len(history[qid]) + 1
            if (record["version"] != version or record["attempt"] != number
                    or path.stem != str(number)
                    or str(record["Revalida ID"]) != str(item["Revalida ID"])
                    or any(record[key] != item[key] for key in ("question ID", "prompt_sha256"))):
                raise ValueError(f"Tentativa incompatível com a entrada: {path}")
            history[qid].append(record)
    return history


def next_params(previous):
    if previous is None:
        return POLICY["initial_temperature"], POLICY["initial_max_tokens"]
    if previous["reason"] == "limite de saída":
        return previous["temperature"], previous["max_tokens"] * 2
    return round(previous["temperature"] + POLICY["temperature_step"], 1), previous["max_tokens"]


def run_version(folder, manifest, version, rows, infer_batch, count_tokens,
                context, run_id, batch_size):
    path = output_path(folder, version)
    status = manifest["versions"][version]
    items = manifest["inputs"][version]["items"]
    history = load_history(folder, version, items)
    saved = read_saved(path, version, rows)
    accepted = dict(saved)
    for qid, records in history.items():
        successes = [tuple(record["accepted"]) for record in records
                     if record.get("accepted") is not None]
        if successes:
            if len(set(successes)) != 1:
                raise ValueError(f"{version}/{qid}: tentativas aceitas conflitantes.")
            if qid in accepted and accepted[qid] != successes[0]:
                raise ValueError(f"{version}/{qid}: XLSX e tentativa aceita divergem.")
            accepted[qid] = successes[0]

    pending_rows = [(row, item) for row, item in zip(rows, items) if row[0] not in accepted]
    if not pending_rows and path.exists():
        if len(saved) != len(accepted):
            save_workbook(path, version, rows, accepted)
        status.update(closed=True, state="completa", accepted=len(rows), pending={},
                      sha256=sha256(path.read_bytes()))
        write_json(folder / "local_campaign.json", manifest)
        print(f"{version}: completa, sem chamadas novas.")
        return
    print(f"{version}: {len(accepted)} reaproveitadas, {len(pending_rows)} a executar; "
          f"lote máximo {batch_size}.")
    lengths = {row[0]: count_tokens(row[4]) for row, _ in pending_rows}
    previous = {}
    pending = {}
    batch_number = 0

    for start_index in range(0, len(pending_rows), batch_size):
        window = pending_rows[start_index:start_index + batch_size]
        for run_attempt in range(1, POLICY["max_attempts_per_run"] + 1):
            jobs = []
            for row, item in window:
                qid = row[0]
                if qid in accepted or qid in pending:
                    continue
                temperature, cap = next_params(previous.get(qid))
                if lengths[qid] + cap > context:
                    pending[qid] = (f"limite de contexto (prompt={lengths[qid]}, "
                                    f"teto solicitado={cap}, contexto={context})")
                    continue
                jobs.append((row, item, temperature, cap))
            if not jobs:
                break

            batch_number += 1
            batch_id = f"{run_id}/{version}/{batch_number}"
            batch_ids = [row[0] for row, _, _, _ in jobs]
            started = perf_counter()
            try:
                outputs = infer_batch([(row[4], temperature, cap)
                                       for row, _, temperature, cap in jobs])
                if len(outputs) != len(jobs):
                    raise RuntimeError("Quantidade de saídas diverge do lote enviado.")
            except Exception as exc:
                outputs = [{"text": None, "finish_reason": None,
                            "error": f"{type(exc).__name__}: {exc}"} for _ in jobs]
            elapsed = perf_counter() - started
            fatal = []
            generated_tokens = 0
            # Salva todas as saídas do lote, inclusive se outro pedido falhar.
            for (row, item, temperature, cap), output in zip(jobs, outputs):
                qid = row[0]
                number = len(history[qid]) + 1
                result = None
                reason = output.get("error")
                infrastructure_error = bool(reason)
                if output.get("finish_reason") == "length":
                    reason = "limite de saída"
                elif not reason and output.get("finish_reason") != "stop":
                    reason = f"término anormal: {output.get('finish_reason')}"
                    infrastructure_error = True
                if not reason:
                    try:
                        result = parse_answer(output.get("text"), version)
                    except ValueError as exc:
                        reason = str(exc)
                record = {**item, "version": version, "attempt": number,
                          "run_id": run_id, "run_attempt": run_attempt,
                          "batch_id": batch_id, "batch_question_ids": batch_ids,
                          "batch_size": len(jobs), "batch_size_limit": batch_size,
                          "batch_duration_seconds": elapsed,
                          "temperature": temperature, "max_tokens": cap, **output,
                          "prompt_tokens": lengths[qid],
                          "duration_seconds": output.get("request_duration_seconds"),
                          "timestamp": now(), "reason": reason, "accepted": result}
                write_json(folder / "attempts" / version / qid / f"{number}.json", record)
                history[qid].append(record)
                generated_tokens += output.get("output_tokens", 0) or 0
                if result is not None:
                    accepted[qid] = result
                elif infrastructure_error:
                    pending[qid] = reason
                    fatal.append(f"{qid}: {reason}")
                previous[qid] = record

            speed = generated_tokens / elapsed if elapsed else 0
            print(f"{version} · lote {batch_number} · {len(jobs)} pedidos · "
                  f"{elapsed:.1f}s · {speed:.1f} tokens/s no lote · "
                  f"{len(accepted)}/{len(rows)} aceitas", flush=True)
            if fatal:
                for row, _ in pending_rows:
                    if row[0] not in accepted and row[0] not in pending:
                        pending[row[0]] = previous.get(row[0], {}).get("reason") or "não executada por interrupção"
                save_workbook(path, version, rows, accepted)
                status.update(closed=False, state="interrompida", accepted=len(accepted),
                              pending=pending, sha256=sha256(path.read_bytes()))
                write_json(folder / "local_campaign.json", manifest)
                raise RuntimeError(f"{version}: falha de execução no lote {batch_id}: " + "; ".join(fatal))
        for row, _ in window:
            if row[0] not in accepted and row[0] not in pending:
                pending[row[0]] = previous.get(row[0], {}).get("reason") or "sem tentativa"

    save_workbook(path, version, rows, accepted)
    status.update(closed=not pending, state="parcial" if pending else "completa",
                  accepted=len(accepted), pending=pending,
                  sha256=sha256(path.read_bytes()))
    write_json(folder / "local_campaign.json", manifest)
    print(f"{version}: {len(accepted)}/{len(rows)}; {len(pending)} pendentes.")


def run_campaign(folder, config, inputs, exams, infer_batch, count_tokens, context):
    folder.mkdir(exist_ok=True)
    with (folder / ".local_campaign.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_id = uuid.uuid4().hex
        manifest = get_manifest(folder, config, inputs, exams, run_id)
        for version in inputs:
            if sha256(Path(inputs[version]["path"]).read_bytes()) != inputs[version]["sha256"]:
                raise ValueError(f"A entrada de {version} mudou após a pré-validação.")
            run_version(folder, manifest, version, exams[version], infer_batch, count_tokens,
                        context, run_id, config["batching"]["size"])


def report(folder, inputs):
    path = folder / "local_campaign.json"
    manifest = read_json(path) if path.is_file() else {"versions": {}}
    rows = []
    for version, _ in VERSIONS:
        if version not in inputs:
            rows.append({"Version": version, "estado": "sem arquivo", "aceitas": 0,
                         "esperadas": None, "arquivo": None, "pendências": {}})
            continue
        entry = manifest["versions"].get(version, {})
        expected = len(inputs[version]["items"])
        accepted = entry.get("accepted", 0)
        pending = entry.get("pending", {})
        rows.append({"Version": version, "estado": entry.get("state", "não executada"),
                     "aceitas": accepted, "esperadas": expected,
                     "arquivo": str(output_path(folder, version)) if output_path(folder, version).exists() else None,
                     "pendências": pending})
    return rows
