import fs from 'node:fs/promises';
import crypto from 'node:crypto';
import path from 'node:path';
import {pathToFileURL} from 'node:url';

const root='/home/janderson/Documentos/revalida-remake';
const skill='/home/janderson/.codex/plugins/cache/openai-primary-runtime/presentations/26.1025.11240/skills/presentations';
const original=`${root}/slides/Revalida_Remake_apresentacao.pptx`;
const originalSha=crypto.createHash('sha256').update(await fs.readFile(original)).digest('hex');
const {finalizePresentation}=await import(pathToFileURL(path.join(skill,'container_tools/artifact_tool_utils.mjs')).href);
const result=await finalizePresentation({
 workspaceDir:root,
 candidatePath:`${root}/.deck-build/mini-wrong-candidate.pptx`,
 finalPath:`${root}/slides/Revalida_Remake_questoes_erro_todas_versoes.pptx`,
 pythonExecutable:'/home/janderson/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3',
 integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),
 layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),
 layoutArgs:['--expected-slide-size-emu','15240000,8572500','--validate-heading-fit','--require-native-table-slide','3'],
 explicitTotalSlideCount:29,
 requiredNativeTableOwnerSlides:[3],
 requiredNativeChartOwnerSlides:[],
 fontPolicy:{basis:'reference',families:['Aptos'],referencePath:original,referenceSha256:originalSha},
 verifyArtifactToolImport:true,
 receiptPath:`${root}/.deck-build/mini-wrong-validation.json`,
});
console.log(JSON.stringify({path:result.finalPath,slides:result.packageIntegrity.slide_count,layout:result.presentationLayout.finding_count}));
