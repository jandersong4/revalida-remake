import path from 'node:path';
import { pathToFileURL } from 'node:url';
const skill='/home/janderson/.codex/plugins/cache/openai-primary-runtime/presentations/26.1025.11240/skills/presentations';
const {finalizePresentation}=await import(pathToFileURL(path.join(skill,'container_tools/artifact_tool_utils.mjs')).href);
const result=await finalizePresentation({
 workspaceDir:'/home/janderson/Documentos/revalida-remake',
 candidatePath:'/home/janderson/Documentos/revalida-remake/.slides-build-good/candidate.pptx',
 finalPath:'/home/janderson/Documentos/revalida-remake/slides/Duas_questoes_Shift_1_bem_formadas.pptx',
 pythonExecutable:'/home/janderson/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3',
 integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),
 layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),
 layoutArgs:['--expected-slide-size-emu','15240000,8572500','--validate-heading-fit'],
 explicitTotalSlideCount:2,
 requiredNativeTableOwnerSlides:[],requiredNativeChartOwnerSlides:[],
 fontPolicy:{basis:'design',families:['Aptos']},
 verifyArtifactToolImport:true,
 receiptPath:'/home/janderson/Documentos/revalida-remake/.slides-build-good/validation.json'
});
console.log(JSON.stringify(result));
