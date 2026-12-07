import path from 'node:path';
import { pathToFileURL } from 'node:url';
const skill='/home/janderson/.codex/plugins/cache/openai-primary-runtime/presentations/26.1025.11240/skills/presentations';
const {finalizePresentation}=await import(pathToFileURL(path.join(skill,'container_tools/artifact_tool_utils.mjs')).href);
const result=await finalizePresentation({
 workspaceDir:'/home/janderson/Documentos/revalida-remake',
 candidatePath:'/home/janderson/Documentos/revalida-remake/.slides-build/candidate.pptx',
 finalPath:'/home/janderson/Documentos/revalida-remake/slides/Comparacao_questoes_Shift_1.pptx',
 pythonExecutable:'/home/janderson/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3',
 integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),
 layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),
 layoutArgs:['--expected-slide-size-emu','15240000,8572500','--validate-heading-fit'],
 explicitTotalSlideCount:5,
 requiredNativeTableOwnerSlides:[],requiredNativeChartOwnerSlides:[],
 fontPolicy:{basis:'design',families:['Aptos']},
 verifyArtifactToolImport:true,
 receiptPath:'/home/janderson/Documentos/revalida-remake/.slides-build/validation.json'
});
console.log(JSON.stringify(result));
