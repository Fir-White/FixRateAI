import { AnalysisTimerBadge, PhotoReviewCard } from "@/entities/execution/PhotoReviewCard";
import { AttemptHistory } from "@/features/analyst/AnalystPanels";
import { ExecutionProtocol,ActsPanel } from "@/features/analyst/AnalystPanels";
import type { ActualExecution,Reading } from "@/shared/types/domain";
import { useContext, useEffect, useRef, useState } from "react";
import { Link, UNSAFE_DataRouterContext, useBlocker, useNavigate, useParams } from "react-router-dom";
import { maintenanceApi, type TaskBundle } from "@/shared/api/maintenance";
import { ApiError, DEMO_MODE } from "@/shared/api/request";
import { technicalInstructions, type StartedInstructionProposal } from "@/shared/api/technicalInstructions";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { formatDate } from "@/shared/lib/format";
import { isTaskOverdue } from "@/shared/lib/operations";
import { useSiteDateTime } from "@/shared/lib/useSiteDateTime";
import { Button } from "@/shared/ui/Button";
import { Callout } from "@/shared/ui/Callout";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { EvidenceComparison } from "@/entities/execution/EvidenceComparison";
import { PhotoEvidenceUpload, type LocalEvidence, type PhotoUploadRequest } from "@/entities/execution/PhotoEvidenceUpload";
import { photoPolicyLabel, photoRequirementProgress } from "@/shared/lib/evidence";
import { ReadOnlyValue } from "@/shared/ui/ContentTheme";
import { answerLabel, attemptStateSummary } from "@/shared/lib/presentation";
import "./execution-redesign.css";
import { TaskStateBadge, OverdueBadge } from "@/shared/ui/StatusBadge";
import { useSession } from "@/shared/session/SessionContext";
import { PageHeader } from "@/shared/ui/PageHeader";
import { FormField, Input, Textarea } from "@/shared/ui/Form";
import { Icon } from "@/shared/ui/Icon";
import { JourneySteps } from '@/shared/ui/JourneySteps';
import { Modal } from "@/shared/ui/Modal";
import { TaskInstructionPanel } from "@/features/instructions/TaskInstructionPanel";
import { StartedInstructionPanel } from "@/features/instructions/StartedInstructionPanel";
import { useMediaQuery } from "@/shared/lib/useMediaQuery";
import { FIELD_MEDIA } from "@/features/executor/fieldViewport";
import { hasWorkspaceReports, workspaceReportBundle, workspaceReportCall, workspaceReportTarget,
  type WorkspaceReportEntry, type WorkspaceReportTarget } from "@/shared/lib/workspaceReport";

interface LocalReport { entry: WorkspaceReportEntry; target: WorkspaceReportTarget | null; offline: boolean }

export function ExecutorTaskPage(){
 const {taskId=""}=useParams();const [refresh,setRefresh]=useState(0);
 const {profile}=useSession();const android=!DEMO_MODE&&hasWorkspaceReports();
 const query=useApiQuery(async():Promise<{bundle:TaskBundle;local?:LocalReport}>=>{
   let bundle: TaskBundle;
   try { bundle=await maintenanceApi.getExecutorTask(taskId); }
   catch(error) {
     if (!(error instanceof TypeError)||!android||!profile?.userId) throw error;
     const entry=await workspaceReportCall<WorkspaceReportEntry|null>("get",{taskId});
     if(!entry)throw new Error("Задание не сохранено. Откройте его на телефоне при наличии связи.");
     bundle=workspaceReportBundle(entry,profile.userId);
     return {bundle,local:{entry,target:workspaceReportTarget(bundle,entry),offline:true}};
   }
   if(!android||!profile?.userId||!bundle.task.assignees.some(a=>a.executorId===profile.userId))return {bundle};
   const entry=await workspaceReportCall<WorkspaceReportEntry|null>("prepare",{taskId}).catch(()=>null);
   if(!entry)return {bundle};
   const target=workspaceReportTarget(bundle,entry);
   return {bundle:target?workspaceReportBundle(entry,profile.userId,bundle):bundle,local:{entry,target,offline:false}};
 },[taskId,refresh,profile?.userId,android],data=>!android&&!DEMO_MODE&&data.bundle.photoAnalysisStatus==="pending");
 if(query.status==="loading")return <LoadingState label="Загрузка задания"/>;
  if(query.status==="error")return <ErrorState description={query.error}
    action={<Button variant="secondary" onClick={()=>setRefresh(n=>n+1)}>Повторить</Button>}/>;
 const {bundle,local}=query.data;
 if(!bundle.task.assignees.some(a=>a.executorId===profile?.userId))return <ErrorState title="Задание назначено другому исполнителю" description="Доступ проверяется сервером."/>;
  return <ExecutionEditor key={`${bundle.task.id}:${bundle.task.revision}:${refresh}`} bundle={bundle} local={local}
   siteName={profile?.siteName} reload={()=>setRefresh(n=>n+1)}/>;
}
 function ExecutionEditor({bundle,local,siteName,reload}:{bundle:TaskBundle;local?:LocalReport;siteName?:string;reload:()=>void}){
  const navigate=useNavigate();
  const dataRouter=useContext(UNSAFE_DataRouterContext);
  const field=useMediaQuery(FIELD_MEDIA);
 const dateTime=useSiteDateTime();const {task,execution,decision}=bundle;
 const school=useSession().profile?.trainingSite===true&&task.dataOrigin==='synthetic_demo'&&!task.equipmentId;
 const allowed=(action:NonNullable<TaskBundle["allowedActions"]>[number])=>!DEMO_MODE&&!!bundle.allowedActions?.includes(action);
 const [localDraft,setLocalDraft]=useState(local?.entry.draft);
 const localTarget=local?.target;
 const localPhotos=localDraft?.photos??[];
  const evidencePhotos=localPhotos.filter((photo):photo is LocalEvidence=>!photo.actKind&&(photo.phase==="before"||photo.phase==="after"));
  const localActs=localPhotos.filter(photo=>photo.actKind);
  const [cameraPending,setCameraPending]=useState(!!local?.entry.cameraPending);
  const [preview,setPreview]=useState<{label:string;url:string}|null>(null);
  const localLocked=cameraPending||!!localDraft?.queued||!!localDraft?.problem||!!localDraft?.locked||!!(local?.entry.draft&&!localTarget);
 const editable=allowed("edit_report")&&!localLocked&&(!hasWorkspaceReports()||!!localTarget);const canStart=allowed("start")&&!local?.offline&&!localLocked;
  const [reportStep,setReportStep]=useState('checklist');
  const [stepTarget,setStepTarget]=useState<string|null>(null);
  const stepsRef=useRef<HTMLDivElement>(null);
  const changeStep=(step:string,target?:string)=>{
    setReportStep(step);
    if (field) setStepTarget(target ?? `execution-${step==="finish"?"report":step}`);
    if (field && localTarget && dirty && !busy && !photoQueueLength && !localLocked) void act(()=>saveLocal("DRAFT"),false);
  };
  useEffect(()=>{
    if (!stepTarget) return;
    const frame=requestAnimationFrame(()=>{
      const target=document.getElementById(stepTarget) ?? stepsRef.current;
      target?.focus({preventScroll:true});
      target?.scrollIntoView({block:"start",behavior:"instant"});
      setStepTarget(null);
    });
    return ()=>cancelAnimationFrame(frame);
  },[stepTarget]);
 const [revision,setRevision]=useState(task.revision);const [narrative,setNarrative]=useState(execution?.narrative??"");
 const [protocol,setProtocol]=useState<{actual:ActualExecution|null;readings:Reading[]}>({actual:execution?.actual?{started_at:execution.actual.started_at??"",performed_at:execution.actual.performed_at??"",person_hours:execution.actual.person_hours??""}:null,readings:execution?.readings??[]});
 const [answers,setAnswers]=useState<Record<string,string|null>>(Object.fromEntries(execution?.checklist.map(i=>[i.id,i.answer])??[]));
 const [notice,setNotice]=useState("");const [busy,setBusy]=useState(false);const [dirty,setDirty]=useState(false);const [confirmSubmit,setConfirmSubmit]=useState(false);
 const [confirmLeave,setConfirmLeave]=useState(false);
 const [photos,setPhotos]=useState(execution?.photos??[]);const [uploadingPhoto,setUploadingPhoto]=useState(false);const [photoQueueLength,setPhotoQueueLength]=useState(0);
 const revisionRef=useRef(task.revision);const mutating=useRef(false);
  const syncUpdate=useRef(reload);syncUpdate.current=reload;
  useEffect(()=>{
    if(!local)return;
    const recovered=()=>syncUpdate.current();
    const captured=()=>void workspaceReportCall<WorkspaceReportEntry|null>("get",{taskId:task.id}).then(updated=>{
      if(!updated)return;
      setLocalDraft(updated.draft);
      setCameraPending(!!updated.cameraPending);
    }).catch(()=>{setNotice("Откройте отчёт заново, чтобы проверить сохранённый снимок.");});
    window.addEventListener("fixrate-report-recovery",recovered);
    window.addEventListener("fixrate-report-camera",captured);
    return ()=>{
      window.removeEventListener("fixrate-report-recovery",recovered);
      window.removeEventListener("fixrate-report-camera",captured);
    };
  },[!!local,task.id]);
  useEffect(()=>{
    if(!preview)return;
    const clear=()=>{if(document.hidden)setPreview(null);};
    document.addEventListener("visibilitychange",clear);
    return ()=>document.removeEventListener("visibilitychange",clear);
  },[preview]);
  useEffect(()=>{if(!dirty&&!photoQueueLength&&!busy)return;const warn=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue="";};window.addEventListener("beforeunload",warn);return()=>window.removeEventListener("beforeunload",warn);},[dirty,photoQueueLength,busy]);
 useEffect(()=>{
   if(!localDraft?.queued)return;
   let active=true,inFlight=false;
   const timer=window.setInterval(async()=>{
     if(inFlight||document.hidden)return;
     inFlight=true;
     try{
       const updated=await workspaceReportCall<WorkspaceReportEntry|null>("get",{taskId:task.id});
       if(!active||!updated)return;
       if(!updated.draft){syncUpdate.current();return;}
       setLocalDraft(updated.draft);
     }catch{/* The queue survives an unavailable WebView session. */}
     finally{inFlight=false;}
   },2000);
   return()=>{active=false;window.clearInterval(timer);};
 },[localDraft?.queued,task.id]);
  const required=execution?.checklist.filter(i=>i.required)??[];
  const serverRequired=Boolean(execution?.checklist.some(item=>item.photoPolicy!=null));
  const attemptId=execution?.id;
  const showPhotoCheck=!!attemptId&&editable&&serverRequired&&reportStep!=="checklist";
  const canCheck=showPhotoCheck&&!local?.offline&&!busy&&photoQueueLength===0;
  const [retryPhotoCheck,setRetryPhotoCheck]=useState(0);
  const photoCheck=useApiQuery(async()=>{
    if(!canCheck||!attemptId)return null;
    const receipt=await maintenanceApi.photoReadiness(task.id,revision,attemptId);
    if(receipt.revision!==revision||receipt.execution_id!==attemptId||
      !Array.isArray(receipt.photo_requirements)||!Array.isArray(receipt.photo_issues))
      throw new Error("Сервер не подтвердил комплект текущей попытки.");
    return receipt;
  },[canCheck,task.id,revision,attemptId,retryPhotoCheck],undefined,
    canCheck?`photo-readiness:${task.id}:${attemptId}:${revision}`:undefined);
  const checkedPhotos=canCheck&&photoCheck.data?.revision===revision&&photoCheck.data.execution_id===attemptId?photoCheck.data:null;
  const photosReady=serverRequired?Boolean(checkedPhotos&&checkedPhotos.photo_issues.length===0):
    !!execution&&photoRequirementProgress(execution.checklist,photos).ready;
  const readyToQueue=serverRequired?photosReady&&evidencePhotos.length===0:
    !!execution&&photoRequirementProgress(execution.checklist,photos,evidencePhotos).ready;
  const photoHint=localTarget&&serverRequired&&(!readyToQueue&&(local?.offline||evidencePhotos.length>0))?
    "Синхронизируйте черновик при наличии связи: сервер должен проверить комплект фотографий.":
    (localTarget?readyToQueue:photosReady)?"Нужные фотографии приложены.":
    serverRequired&&!checkedPhotos?"Комплект фотографий ещё не подтверждён.":"Приложите обязательные фотографии.";
 const filled=required.filter(i=>i.answerKind==="boolean"?answers[i.id]==="done":answers[i.id]!==null&&answers[i.id]!==undefined&&String(answers[i.id]).trim()!=="").length;
 const changeAnswer=(id:string,value:string|null)=>{setAnswers(prev=>({...prev,[id]:value}));setDirty(true);};
 const saveDraft=async()=>{const saved=await maintenanceApi.saveReport(task.id,revisionRef.current,narrative,answers,protocol);revisionRef.current=saved.task.revision;setRevision(saved.task.revision);setDirty(false);return saved.task.revision;};
 const saveLocal=async(mode:"DRAFT"|"SYNC"|"SUBMIT")=>{
   const updated=await workspaceReportCall<WorkspaceReportEntry>("save",{target:localTarget,mode,text:{narrative,answers,...protocol}});
   setLocalDraft(updated.draft);setDirty(false);
 };
 const saveAttachment=async(file:File,action:"photo"|"act",fields:Record<string,string>)=>{
   if(dirty)await saveLocal("DRAFT");
   const blob=URL.createObjectURL(file);
   try{
     const updated=await workspaceReportCall<WorkspaceReportEntry>(action,{target:localTarget,...fields,blob});
     setLocalDraft(updated.draft);
   }finally{URL.revokeObjectURL(blob);}
 };
 const removeAttachment=(id:string)=>void act(async()=>{
   const updated=await workspaceReportCall<WorkspaceReportEntry>("remove",{target:localTarget,photoId:id});
   setLocalDraft(updated.draft);
 },false);
  const act=async(action:()=>Promise<unknown>,refresh=true)=>{if(mutating.current)return;mutating.current=true;setBusy(true);setNotice("");try{await action();if(refresh)reload();}catch(error){setNotice(error instanceof TypeError?"Нет связи. Проверьте интернет и повторите действие.":error instanceof Error?error.message:"Не удалось выполнить действие. Попробуйте ещё раз.");}finally{mutating.current=false;setBusy(false);}};
  const instructionBlocked=localTarget&&(dirty||localDraft)?
    "Сначала синхронизируйте правки с телефона. Если предложение устареет, попросите инженера отправить новое.":undefined;
  const agreeToInstructions=async(proposal:StartedInstructionProposal)=>{
   if(mutating.current||photoQueueLength>0)throw new Error("Дождитесь завершения сохранения или загрузки.");
   if(instructionBlocked)throw new Error(instructionBlocked);
   if(!editable||proposal.task_id!==task.id||proposal.execution_id!==attemptId||proposal.expected_revision!==revisionRef.current)
     throw new ApiError(409,"Предложение относится к другой ревизии.");
   mutating.current=true;setBusy(true);
   try{
    const accepted=await technicalInstructions.confirmStartedProposal(task.id,proposal.proposal_id,{
      expected_revision:proposal.expected_revision,execution_id:proposal.execution_id,
    });
    if(accepted.status!=="confirmed"||accepted.task_id!==task.id||accepted.proposal_id!==proposal.proposal_id||
        accepted.execution_id!==attemptId||accepted.revision!==proposal.expected_revision+1)
      throw new Error("Не удалось проверить квитанцию. Перечитайте предложение перед повтором.");
    revisionRef.current=accepted.revision;setRevision(accepted.revision);
    if(localTarget)reload();
   }finally{mutating.current=false;setBusy(false);}
  };
  const capturePhoto=(itemId:string,phase:LocalEvidence["phase"],viewKey:string)=>void act(async()=>{
    if(photoQueueLength)throw new Error("Повторите загрузку фото или уберите файл из очереди перед съёмкой.");
    if(dirty)await saveLocal("DRAFT");
    setCameraPending(true);
    try { await workspaceReportCall("prepareCamera",{target:localTarget,itemId,phase,viewKey}); }
    catch(error){setCameraPending(false);throw error;}
  },false);
  const previewPhoto=(photo:LocalEvidence)=>void act(async()=>{
    const url=await workspaceReportCall<string>("previewPhoto",{taskId:task.id,photoId:photo.id});
    if(!url.startsWith("data:image/jpeg;base64,"))throw new Error("Не удалось открыть локальное фото.");
    setPreview({label:`Фото ${photo.phase==="before"?"до":"после"} · ${photo.viewKey}`,url});
  },false);
  const uploadPhoto=async({file,itemId,phase,viewKey}:PhotoUploadRequest)=>{
  if(mutating.current)throw new Error("Дождитесь завершения текущего сохранения.");
  mutating.current=true;setBusy(true);setUploadingPhoto(true);setNotice("");
   try{
     if(localTarget)await saveAttachment(file,"photo",{itemId,phase,viewKey});
     else{
       const saved=dirty?await saveDraft():revisionRef.current;const result=await maintenanceApi.upload(task.id,saved,itemId,phase,viewKey,file);revisionRef.current=result.task.revision;setRevision(result.task.revision);setPhotos(result.execution?.photos??[]);
     }
   }
  finally{mutating.current=false;setUploadingPhoto(false);setBusy(false);}
  };
  const ready = filled===required.length && (localTarget?readyToQueue:photosReady) && photoQueueLength===0;
  const start = () => act(()=>maintenanceApi.start(task.id,revision));
  const startLabel = task.state==="rework_required"?"Начать новую попытку":"Приступить к работе";
  const taskList = "/executor/tasks";
  const reportClosed = task.state === "submitted" || task.state === "accepted";
  const ask = (label:string,focus?:string) => !DEMO_MODE && <Link to={`/assistant?${new URLSearchParams({task:task.id,...focus&&{focus}})}`} target="_blank"
    rel="noopener noreferrer" className="field-context-ai"><Icon name="assistant" size={17}/>{label}<span aria-hidden="true">↗</span></Link>;
  const readiness = editable && <div className="journey-next"><div><h3>Готовность отчёта</h3>
    <p>Обязательные ответы: {filled} из {required.length}. {photoHint} Фактические данные и документы проверяются при сдаче.</p></div>
    <div className="flex flex-wrap gap-2">
      {filled<required.length&&<Button variant="secondary" onClick={()=>changeStep("checklist")}>Заполнить ответы</Button>}
      {!(localTarget?readyToQueue:photosReady)&&<Button variant="secondary" onClick={()=>changeStep("photos")}>Добавить фото</Button>}
    </div></div>;
  return <div className="space-y-5 executor-editor"><Link to={taskList} className="ops-back" onClick={event=>{
   if(!dataRouter&&(dirty||busy||photoQueueLength>0)){event.preventDefault();setConfirmLeave(true);}
  }}><Icon name="back" size={17}/>Мои задания</Link>
  <PageHeader title={task.title} description={[!field&&task.code, school?'Работа по системе':task.equipmentName, siteName].filter(Boolean).join(" · ")}/>
   <div className="flex flex-wrap items-center gap-2"><TaskStateBadge state={task.state}/>{isTaskOverdue(task)&&<OverdueBadge/>}<span className="text-xs text-muted">{execution?`Попытка №${execution.attemptNumber}`:"Выполнение ещё не начато"}</span>{!field&&ask("Спросить ИИ по наряду")}</div>
  {field&&decision&&<Callout tone={decision.verdict==="accepted"?"success":"warning"} title={decision.verdict==="accepted"?"Работа принята":"Причина возврата"}>
    <p>{decision.reason}</p><p className="mt-2 text-sm text-muted">Проверяющий: {decision.decidedBy}</p>
    {decision.verdict!=="accepted"&&<button type="button" className="field-item-photo" onClick={()=>{
      const history=document.getElementById("executor-attempt-history") as HTMLDetailsElement | null;
      if(history){history.open=true;history.querySelector("summary")?.focus();history.scrollIntoView({block:"start"});}
    }}>Открыть историю попыток <Icon name="chevron" size={16}/></button>}
    {decision.verdict!=="accepted"&&ask("Спросить ИИ о замечании","rework")}
  </Callout>}
  <div className="fr-attempt-layout"><aside className="fr-attempt-context"><h2>{field?"Сроки и оборудование":"Текущая попытка"}</h2>{!field&&<p>{attemptStateSummary(task.state)}</p>}<div className="execution-deadline"><div><span>Обязательный срок</span><strong>{formatDate(task.mandatoryDueDate)}</strong></div><div><span>Плановое начало</span><strong>{dateTime(task.scheduledStart)}</strong></div>{task.equipmentId&&<Link to={`/equipment/${task.equipmentId}`} className="text-xs text-accent">Паспорт оборудования ↗</Link>}</div></aside><div className="fr-attempt-content space-y-5">
  {!field&&task.summary&&<p className="execution-instruction">{task.summary}</p>}
  <details className="execution-section space-y-3" open={!execution||canStart} aria-label="Инструкция перед началом работ"><summary className="font-semibold cursor-pointer">Инструкция и безопасность</summary><p className="whitespace-pre-wrap text-sm leading-6">{task.instructions||'Инструкция не указана. Уточните порядок и безопасность работ у инженера.'}</p>{!DEMO_MODE&&!local?.offline&&<TaskInstructionPanel taskId={task.id} taskRevision={revision}/>}<p className="text-xs text-muted">Бригада: {task.crewSize==null?'не указана':`${task.crewSize} чел.`} Плановая длительность: {task.durationMinutes==null?'не указана':`${task.durationMinutes} мин.`}</p>{field&&ask("Спросить ИИ по наряду")}</details>
  {!DEMO_MODE&&!local?.offline&&attemptId&&<StartedInstructionPanel taskId={task.id} revision={revision} executionId={attemptId}
    editable={editable} busy={busy||photoQueueLength>0} confirmationBlocked={instructionBlocked} onConfirm={agreeToInstructions}/>}
  {field&&task.summary&&<p className="execution-instruction">{task.summary}</p>}
  {!field&&decision&&<Callout tone={decision.verdict==="accepted"?"success":"warning"} title={decision.verdict==="accepted"?"Работа принята":"Основание возврата"}><p>{decision.reason}</p><p className="mt-2 text-sm text-muted">Проверяющий: {decision.decidedBy}</p></Callout>}
  {DEMO_MODE&&<Callout tone="neutral">DEMO · Отчёт доступен для просмотра. Начало работ, изменение ответов, загрузка фото и сдача требуют рабочего API.</Callout>}
  {local?.offline&&<Callout tone="warning">Нет связи. Открыта последняя сохранённая копия задания.</Callout>}
  {hasWorkspaceReports()&&allowed("edit_report")&&!localTarget&&!localDraft&&<Callout tone="warning">Не удалось подготовить сохранение на телефоне. Откройте задание заново при наличии связи.</Callout>}
  {localDraft?.queued&&<Callout tone="neutral">Отчёт в очереди. Это ещё не подтверждение доставки на сервер.</Callout>}
  {(cameraPending||localDraft?.problem||localDraft?.locked&&!localDraft.queued||localDraft&&!localTarget)&&<Callout tone="warning" title="Изменения остались на телефоне">
    <p>{cameraPending?"Съёмка ещё не завершена. Если камера закрылась, восстановите снимок из локального черновика."
      :`${localDraft?.problem??"На сервере другая версия отчёта."} Откройте черновик, чтобы сверить данные.`}</p>
    <Button variant="secondary" className="mt-2" disabled={busy} onClick={()=>void act(
      ()=>workspaceReportCall("openRecovery",{taskId:task.id}),false)}>Открыть локальный черновик</Button>
  </Callout>}
 {notice&&<div role="alert"><Callout tone="danger">{notice}</Callout></div>}
  {canStart&&!field&&<Button disabled={busy} onClick={start}><Icon name="check" size={18}/>{startLabel}</Button>}
  {!DEMO_MODE&&task.state==="in_progress"&&!allowed("edit_report")&&<Callout tone="neutral">Отчёт текущей попытки ведёт другой участник бригады. Вам доступен просмотр.</Callout>}
 {!execution&&<div className="execution-not-started"><Icon name="tasks" size={25}/><strong>Чек-лист откроется после начала работ</strong><p>Ответы и фотографии будут привязаны к текущей попытке выполнения.</p></div>}
  {execution&&<><div ref={stepsRef} tabIndex={-1}><JourneySteps label="Выполнение задания" value={reportStep} onChange={changeStep} steps={[
    {id:'checklist',title:field?'Чек-лист':'Выполнить чек-лист',description:field?undefined:'Следуйте инструкции и отметьте результат каждого пункта.',content:()=> <>
  <section id="execution-checklist" tabIndex={-1} className="execution-section"><header><div><h2>Чек-лист</h2></div><span className="execution-progress">{filled} / {required.length}<small>обязательных ответов</small></span></header>
 <div className="execution-progress-track"><span style={{width:`${required.length?filled/required.length*100:0}%`}}/></div>
  <div className="execution-checklist">{execution.checklist.map((item,index)=><div key={item.id} className="execution-check-item"><span className="execution-check-number">{String(index+1).padStart(2,"0")}</span><div className="execution-check-content"><label htmlFor={`answer-${item.id}`} className="execution-item-label">{item.text}{item.required&&<span aria-label="обязательный"> *</span>}</label>{(item.photoPolicy||item.photoRequired)&&(field&&editable&&allowed("upload_photo")&&(!item.photoPolicy||item.photoPolicy.before+item.photoPolicy.after>0)?
    <button type="button" className="field-item-photo" onClick={()=>changeStep("photos",`execution-photo-${item.id}`)}><Icon name="camera" size={16}/>{item.photoPolicy?photoPolicyLabel(item.photoPolicy):"Фото до и после"} <Icon name="chevron" size={15}/></button>
    :<p className="execution-photo-required"><Icon name="camera" size={13}/>{item.photoPolicy?photoPolicyLabel(item.photoPolicy):"Требуются фотографии до и после"}</p>)}
 {!editable?<ReadOnlyValue label="Сохранённый ответ">{answerLabel(answers[item.id])}{item.unit?` ${item.unit}`:""}</ReadOnlyValue>:item.answerKind==="boolean"?<label className="execution-checkbox"><input id={`answer-${item.id}`} type="checkbox" checked={answers[item.id]==="done"} disabled={!editable||busy} onChange={e=>changeAnswer(item.id,e.target.checked?"done":"not_done")}/><span>{answers[item.id]==="done"?"Выполнено":answers[item.id]==="not_done"?"Не выполнено":answers[item.id]==="not_applicable"?"Не применимо":"Отметить выполнение"}</span></label>:<div className="execution-measurement"><Input id={`answer-${item.id}`} inputMode={item.answerKind==="number"?"decimal":"text"} autoComplete="off" value={answers[item.id]??""} disabled={!editable||busy} onChange={e=>changeAnswer(item.id,e.target.value)} placeholder={item.answerKind==="number"?"Введите показание":"Введите ответ"}/>{item.unit&&<span>{item.unit}</span>}</div>}
  </div></div>)}</div>{field&&ask("Спросить ИИ по чек-листу","checklist")}</section>
  {!field&&<div className="journey-footer"><span className="text-sm text-muted">{localTarget?"Нажмите «Сохранить на телефоне», чтобы не потерять правки без сети.":"Ответы сохраняются кнопкой «Сохранить»."}</span><Button variant="secondary" onClick={()=>changeStep(school?'finish':'photos')}>{school?'Далее: отчёт →':'Далее: фотографии →'}</Button></div>}</>},
    {id:'photos',title:field?'Фото':'Добавить фотографии',description:field?undefined:'Приложите фотографии к нужным пунктам текущей попытки.',content:()=> <>
  <section id="execution-photos" tabIndex={-1} className="execution-section"><header><div><h2>Фотоотчёт</h2></div><span className="text-xs text-muted">{photos.length} фото на сервере</span></header>
   {field&&ask("Спросить ИИ о фотографиях","photos")}
   {(editable&&allowed("upload_photo"))||evidencePhotos.length>0?<PhotoEvidenceUpload checklist={execution.checklist} photos={photos}
     disabled={!editable||!allowed("upload_photo")||busy&&!uploadingPhoto} onUpload={uploadPhoto} onPendingChange={setPhotoQueueLength}
      localMode={!!localTarget} directCapture={field||!!localTarget} localPhotos={evidencePhotos}
      onCapture={localTarget?capturePhoto:undefined} onPreview={previewPhoto} onRemoveLocal={editable?removeAttachment:undefined}
      serverRequired={serverRequired} serverCheck={checkedPhotos}
      draft={editable&&!local?.offline&&execution.state==="draft"?{taskId:task.id,revision,executionId:execution.id}:undefined}
   />:<EvidenceComparison photos={photos} checklist={execution.checklist}/>}
 </section>
  {!field&&<div className="journey-footer"><Button variant="ghost" onClick={()=>changeStep('checklist')}>← К чек-листу</Button><Button variant="secondary" onClick={()=>changeStep('finish')}>Далее: проверить и сдать →</Button></div>}</>},
    {id:'finish',title:field?'Отчёт':'Итоговый отчёт',description:field?undefined:'Укажите фактическое время, показания и комментарий. Затем передайте отчёт инженеру.',content:()=> <div id="execution-report" tabIndex={-1} className="space-y-5">
  {field&&<>{readiness}{ask("Спросить ИИ по отчёту","report")}</>}
 <ExecutionProtocol task={task} execution={execution} value={protocol} onChange={v=>{setProtocol(v);setDirty(true);}} disabled={!editable||busy} readOnly={!editable}/>
 <ActsPanel beforeWrite={()=>dirty?saveDraft():Promise.resolve(revisionRef.current)} task={{...task,revision}} execution={execution}
   editable={editable} disabled={busy||photoQueueLength>0} onBusyChange={value=>{mutating.current=value;setBusy(value);}} onSaved={reload}
   onSaveLocal={localTarget?(file,kind)=>saveAttachment(file,"act",{kind}):undefined}/>
 {localActs.length>0&&<ul aria-label="Акты на телефоне" className="space-y-2">{localActs.map(act=><li key={act.id} className="flex flex-wrap items-center gap-2">
   <span>{act.actKind} · на телефоне</span>
   {editable&&<Button variant="ghost" size="sm" disabled={busy} onClick={()=>removeAttachment(act.id)}>Убрать скан</Button>}
 </li>)}</ul>}
 <section id="execution-comment" className="execution-section"><header><div><h2>Комментарий к работе</h2></div></header>{!editable?<ReadOnlyValue label="Что выполнено и какие замечания остались">{narrative||"Комментарий не указан"}</ReadOnlyValue>:<FormField label="Что выполнено и какие замечания остались" htmlFor="executor-narrative"><Textarea id="executor-narrative" rows={4} value={narrative} disabled={!editable||busy} onChange={e=>{setNarrative(e.target.value);setDirty(true);}} placeholder="Укажите обстоятельства, которые не видны на фотографиях"/></FormField>}</section>
  {!field&&readiness}</div>},
  ].filter(step=>!school||step.id!=='photos')}/></div>
  {showPhotoCheck&&<div aria-label="Проверка комплектности фотографий">
    {canCheck&&photoCheck.status==="error"?<div role="alert"><Callout tone="warning" title="Не удалось проверить комплект">
      <p>{photoCheck.error}</p><Button variant="secondary" onClick={()=>setRetryPhotoCheck(n=>n+1)}>Повторить проверку фото</Button>
    </Callout></div>:checkedPhotos?checkedPhotos.photo_issues.length>0&&<Callout tone="warning" title="Комплект фотографий неполный">
      <ul className="space-y-1 [overflow-wrap:anywhere]">{checkedPhotos.photo_issues.map((issue,index)=><li key={index}>{issue}</li>)}</ul>
    </Callout>:canCheck&&<p role="status" className="text-sm text-muted">Проверяем комплект фотографий…</p>}
  </div>}
  {editable&&<div className="execution-submit-bar"><div role="status"><strong>{uploadingPhoto?"Сохранение фотографий…":photoQueueLength?`Фотографий в очереди: ${photoQueueLength}`:busy?"Сохранение…":dirty?"Есть несохранённые изменения":localDraft?"Черновик сохранён на телефоне":"Текущие ответы сохранены"}</strong><span>{localTarget?"Для передачи синхронизируйте черновик или подтвердите сдачу.":"Ответы сохраняются перед загрузкой фото и сдачей."}</span></div><Button variant="secondary" disabled={busy||photoQueueLength>0||!dirty} onClick={()=>localTarget?act(()=>saveLocal("DRAFT"),false):act(saveDraft)}>{localTarget?"Сохранить на телефоне":"Сохранить"}</Button>
   {localTarget&&localDraft&&<Button variant="secondary" disabled={busy||photoQueueLength>0} onClick={()=>act(()=>saveLocal("SYNC"),false)}>Синхронизировать черновик</Button>}
    {!field&&reportStep==="finish"&&allowed("submit")&&<Button disabled={busy||!ready} onClick={()=>setConfirmSubmit(true)}>{localTarget?"Поставить на отправку":"Сдать работу"}<Icon name="chevron" size={16}/></Button>}</div>}
 {!editable&&<Callout tone="neutral">{attemptStateSummary(task.state)}</Callout>}
 {bundle.photoAnalysisStatus==="pending"&&<Callout tone="neutral"><div className="flex flex-wrap items-center justify-between gap-2"><p role="status">Фотографии анализируются автоматически. Результат появится без обновления страницы.</p><AnalysisTimerBadge active/></div></Callout>}
 {bundle.review&&<PhotoReviewCard review={bundle.review} formatDateTime={dateTime}/>}
 </>}
  </div></div><details id="executor-attempt-history" className="fr-rule-section"><summary>История выполнения и предыдущие попытки</summary><AttemptHistory taskId={task.id}/></details>
  {field&&canStart&&<div className="field-start-action"><Button disabled={busy} onClick={start}><Icon name="check" size={19}/>{startLabel}</Button></div>}
   {field&&execution&&!canStart&&<div className="field-step-actions" aria-label="Следующее действие">
     {reportClosed||(reportStep==="finish"&&(!editable||!allowed("submit")))
       ? <Link to={taskList} className="field-link">Мои задания <Icon name="chevron" size={17}/></Link>
       : <>{reportStep==="checklist"&&<Button onClick={()=>changeStep(school?"finish":"photos")}>{school?"Далее: отчёт":"Далее: фотографии"} <Icon name="chevron" size={17}/></Button>}
           {reportStep==="photos"&&<Button onClick={()=>changeStep("finish")}>Далее: проверить отчёт <Icon name="chevron" size={17}/></Button>}
           {reportStep==="finish"&&editable&&allowed("submit")&&<Button disabled={busy||!ready} onClick={()=>setConfirmSubmit(true)}>{localTarget?"Поставить на отправку":"Сдать работу"}<Icon name="chevron" size={16}/></Button>}</>}
  </div>}
  <Modal open={confirmSubmit} onClose={()=>setConfirmSubmit(false)} title="Передать отчёт инженеру?" description={localTarget?"Отчёт будет сохранён на телефоне и поставлен в очередь. Сдачу подтверждает сервер.":"Ответы будут сохранены. После сдачи эта попытка станет недоступной для редактирования."} footer={<><Button variant="secondary" onClick={()=>setConfirmSubmit(false)}>Проверить ещё раз</Button><Button disabled={busy||!ready} onClick={()=>{setConfirmSubmit(false);void(localTarget?act(()=>saveLocal("SUBMIT"),false):act(async()=>{const saved=dirty?await saveDraft():revisionRef.current;return maintenanceApi.submit(task.id,saved);}));}}>Подтвердить сдачу</Button></>}><p className="text-sm text-ink-soft">Заполнено обязательных ответов: {filled} из {required.length}. Фотографий: {photos.length+evidencePhotos.length}. Полноту отчёта проверит сервер.</p></Modal>
  {preview&&<Modal open title={preview.label} description="На телефоне · не отправлено" onClose={()=>setPreview(null)} size="wide">
    <img src={preview.url} alt={preview.label} className="evidence-full" />
  </Modal>}
  {dataRouter ? <ReportRouteGuard dirty={dirty} busy={busy} pending={photoQueueLength>0} notice={notice}
    save={leave=>void act(async()=>{if(localTarget)await saveLocal("DRAFT");else await saveDraft();leave();},false)}/>
    : <ReportLeaveDialog open={confirmLeave} dirty={dirty} busy={busy} pending={photoQueueLength>0} notice={notice}
      stay={()=>setConfirmLeave(false)} leave={()=>navigate(taskList)}
      save={()=>void act(async()=>{if(localTarget)await saveLocal("DRAFT");else await saveDraft();navigate(taskList);},false)}/>}
  </div>;
}

function ReportRouteGuard({dirty,busy,pending,notice,save}:{
  dirty:boolean;busy:boolean;pending:boolean;notice:string;save:(leave:()=>void)=>void;
}) {
  const blocker=useBlocker(({currentLocation,nextLocation}) =>
    (dirty||busy||pending)&&currentLocation.pathname!==nextLocation.pathname);
  return <ReportLeaveDialog open={blocker.state==="blocked"} dirty={dirty} busy={busy} pending={pending} notice={notice}
    stay={()=>{if(blocker.state==="blocked")blocker.reset();}}
    leave={()=>{if(blocker.state==="blocked")blocker.proceed();}}
    save={()=>{if(blocker.state==="blocked")save(blocker.proceed);}}/>;
}

function ReportLeaveDialog({open,dirty,busy,pending,notice,stay,leave,save}:{
  open:boolean;dirty:boolean;busy:boolean;pending:boolean;notice:string;stay:()=>void;leave:()=>void;save:()=>void;
}) {
  const blocked=busy||pending;
  return <Modal open={open} title={dirty?"Есть несохранённые изменения":"Есть незавершённые загрузки"}
    onClose={stay}
    footer={<>
      <Button variant="secondary" onClick={stay}>Вернуться к отчёту</Button>
      <Button variant="danger" disabled={blocked} onClick={leave}>Выйти без сохранения</Button>
      {dirty&&<Button disabled={blocked} onClick={save}>Сохранить и выйти</Button>}
    </>}>
    <p className="text-ink-soft">{blocked?"Завершите сохранение или загрузку фото. Если загрузка не удалась, повторите её в разделе «Фото».":"Сохраните ответы и фактические данные перед выходом."}</p>
    {notice&&<Callout tone="danger">{notice}</Callout>}
  </Modal>;
}
