"use client";
import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { Investigator, Release } from "./investigator";
import { get, post, download, ApiError, type Page, type Project, type Access, type Dataset, type Version, type Experiment, type Run, type Metrics, type Case, type CaseDetail, type Span, type ReviewCase, type Audit } from "./api";

const base = "/api/v1/projects";
const empty = <T,>(): Page<T> => ({ items: [], offset: 0, limit: 50, has_more: false });
const terminal = new Set(["COMPLETED","PARTIAL","FAILED_INFRA","CANCELLED"]);
const percent = (n: number | null) => n === null ? "Not assessed" : (n * 100).toFixed(1) + "%";
type Tab = "Overview" | "Datasets" | "Experiments" | "Runs" | "Investigator" | "Release" | "Review" | "Audit";
function Tag({ value }: { value: string }) {
  const kind = ["PASS","COMPLETED","DONE","ASSESSED"].includes(value) ? "good" : ["FAIL","FAILED_INFRA","ERROR","DEAD"].includes(value) ? "bad" : ["INCONCLUSIVE","NOT_EVALUATED","CANCELLED","PARTIAL"].includes(value) ? "warn" : "neutral";
  return <span className={"tag " + kind}>{value.replaceAll("_", " ")}</span>;
}
function Panel({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return <section className="panel"><h2>{title}</h2>{description && <p className="muted">{description}</p>}{children}</section>;
}
function Pager<T>({ page, load, disabled }: { page: Page<T>; load: (offset: number) => void; disabled: boolean }) {
  return <div className="pager"><span>{page.items.length ? page.offset + 1 : 0}–{page.offset + page.items.length}</span><button type="button" className="secondary" disabled={disabled || page.offset === 0} onClick={() => load(Math.max(0, page.offset - page.limit))}>Previous</button><button type="button" className="secondary" disabled={disabled || !page.has_more} onClick={() => load(page.offset + page.limit)}>Next</button></div>;
}
function Stat({ label, value }: { label: string; value: ReactNode }) {
  return <div className="stat"><span>{label}</span><strong>{value}</strong></div>;
}
export default function Workbench() {
  const [draftToken,setDraftToken] = useState("");
  const [token,setToken] = useState("");
  const [projects,setProjects] = useState<Project[]>([]);
  const [projectId,setProjectId] = useState("");
  const [access,setAccess] = useState<Access | null>(null);
  const [tab,setTab] = useState<Tab>("Overview");
  const [datasets,setDatasets] = useState<Page<Dataset>>(empty);
  const [experiments,setExperiments] = useState<Page<Experiment>>(empty);
  const [runs,setRuns] = useState<Page<Run>>(empty);
  const [version,setVersion] = useState<Version | null>(null);
  const [run,setRun] = useState<Run | null>(null);
  const [metrics,setMetrics] = useState<Metrics | null>(null);
  const [cases,setCases] = useState<Page<Case>>(empty);
  const [detail,setDetail] = useState<CaseDetail | null>(null);
  const [spans,setSpans] = useState<Span[]>([]);
  const [review,setReview] = useState<Page<ReviewCase>>(empty);
  const [audit,setAudit] = useState<Page<Audit>>(empty);
  const [reviewVersion,setReviewVersion] = useState("");
  const [reviewCase,setReviewCase] = useState("");
  const [datasetName,setDatasetName] = useState("Demonstration");
  const [datasetVersion,setDatasetVersion] = useState("v1");
  const [label3,setLabel3] = useState("3");
  const [label7,setLabel7] = useState("8");
  const [selectedDataset,setSelectedDataset] = useState("");
  const [experimentName,setExperimentName] = useState("Fixture experiment");
  const [seed,setSeed] = useState("12");
  const [expKey,setExpKey] = useState("");
  const [runKey,setRunKey] = useState("");
  const [selectedExperiment,setSelectedExperiment] = useState("");
  const [rubric,setRubric] = useState("");
  const [decision,setDecision] = useState("ACCEPT");
  const [rationale,setRationale] = useState("");
  const [attestation,setAttestation] = useState(false);
  const [filter,setFilter] = useState("ALL");
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  const [error,setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  const projectPath = base + "/" + projectId;
  const canExecute = access?.permissions.includes("EXECUTE") ?? false;
  const canReview = access?.permissions.includes("REVIEW") ?? false;
  function clearProject() {
    setAccess(null);setDatasets(empty());setExperiments(empty());setRuns(empty());setVersion(null);setRun(null);setMetrics(null);
    setCases(empty());setDetail(null);setSpans([]);setReview(empty());setAudit(empty());setReviewVersion("");setReviewCase("");
    setSelectedDataset("");setSelectedExperiment("");setRubric("");setRationale("");setAttestation(false);setFilter("ALL");setTab("Overview");
  }
  function logout() {
    controller.current?.abort();controller.current=null;setBusy(false);setToken("");setDraftToken("");setProjects([]);setProjectId("");
    clearProject();setMessage("");setError("");
  }
  async function action(fn: (signal: AbortSignal) => Promise<void>) {
    if (controller.current) return;
    const c = new AbortController();controller.current=c;setBusy(true);setError("");setMessage("");
    try { await fn(c.signal); }
    catch (e) {
      if (!c.signal.aborted) {
        if (e instanceof ApiError && e.status === 401 && token) { logout();setError("Session expired. Reconnect with a valid bearer token."); }
        else setError(e instanceof ApiError ? e.message + (e.correlation ? " · " + e.correlation : "") : "Operation failed. Check input or connection.");
      }
    } finally { if (controller.current === c) { controller.current=null;setBusy(false); } }
  }
  async function loadProject(id: string, signal: AbortSignal, bearer=token) {
    const p=base+"/"+id;
    const [a,d,e,r]=await Promise.all([get<Access>(bearer,p+"/permissions",signal),get<Page<Dataset>>(bearer,p+"/datasets",signal),get<Page<Experiment>>(bearer,p+"/experiments",signal),get<Page<Run>>(bearer,p+"/runs",signal)]);
    signal.throwIfAborted();setAccess(a);setDatasets(d);setExperiments(e);setRuns(r);
    setSelectedDataset(d.items[0]?.version_id ?? "");setSelectedExperiment(e.items.find(x=>x.profile==="workbench-fixture")?.id ?? "");
  }
  function connect(e: FormEvent) {
    e.preventDefault();
    const bearer=draftToken.trim();
    void action(async signal=>{
      const p=await get<Page<Project>>(bearer,base+"?limit=100",signal);
      setToken(bearer);setDraftToken("");setProjects(p.items);
      if (p.items.length===1) {setProjectId(p.items[0].id);await loadProject(p.items[0].id,signal,bearer);}
      setMessage("Authenticated. Select a project to continue.");
    });
  }
  function changeProject(id: string) {
    clearProject();setProjectId(id);if(id)void action(signal=>loadProject(id,signal));
  }
  async function refreshRun(id: string, signal: AbortSignal) {
    const path=projectPath+"/runs/"+id;
    const [r,m,c]=await Promise.all([get<Run>(token,path,signal),get<Metrics>(token,path+"/metrics",signal),get<Page<Case>>(token,path+"/cases",signal)]);
    signal.throwIfAborted();setRun(r);setRuns(prev=>({...prev,items:prev.items.map(item=>item.run_id===r.run_id?{...item,...r}:item)}));setMetrics(m);setCases(c);setDetail(null);setSpans([]);setFilter("ALL");
  }
  function openRun(id: string) {setTab("Runs");void action(signal=>refreshRun(id,signal));}
  function publish(e: FormEvent) {
    e.preventDefault();
    void action(async signal=>{
      const body={name:datasetName,dataset:{version:datasetVersion,domain:"SQL",source:"local synthetic fixture demonstration",license:"CC0",cases:[
        {case_key:"sentinel-3",split:"DEVELOPMENT",group_key:"sentinel-3",prompt:"Return the synthetic sentinel three.",expected_semantics:{fixture:true},accepted_outputs:[{value:Number(label3)}],refusal_conditions:[],source_refs:["workbench-fixture-v1"]},
        {case_key:"sentinel-7",split:"DEVELOPMENT",group_key:"sentinel-7",prompt:"Return the synthetic sentinel seven.",expected_semantics:{fixture:true},accepted_outputs:[{value:Number(label7)}],refusal_conditions:[],source_refs:["workbench-fixture-v1"]}
      ]}};
      const result=await post<{version_id:string}>(token,projectPath+"/datasets",body,signal);
      setDatasets(await get<Page<Dataset>>(token,projectPath+"/datasets",signal));setSelectedDataset(result.version_id);
      setMessage("Dataset version sealed.");
    });
  }
  function buildExperiment(e: FormEvent) {
    e.preventDefault();
    void action(async signal=>{
      const r=await post<{experiment_id:string;replayed:boolean}>(token,projectPath+"/experiments",{name:experimentName,dataset_version_id:selectedDataset,seed:Number(seed)},signal,expKey);
      setExperiments(await get<Page<Experiment>>(token,projectPath+"/experiments",signal));setSelectedExperiment(r.experiment_id);
      setMessage(r.replayed?"Existing experiment returned.":"Experiment created.");
    });
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    void action(async signal=>{
      const r=await post<Run>(token,projectPath+"/runs",{experiment_id:selectedExperiment},signal,runKey);
      setRuns(await get<Page<Run>>(token,projectPath+"/runs",signal));setTab("Runs");await refreshRun(r.run_id,signal);
      setMessage("Run accepted: "+r.run_id);
    });
  }
  function openVersion(id: string, hidden=false) {
    void action(async signal=>{setVersion(await get<Version>(token,projectPath+"/datasets/"+id+"?include_hidden="+hidden,signal));});
  }
  function openReview(id: string) {
    setReviewVersion(id);setReviewCase("");setReview(empty());
    if(id)void action(async signal=>{setReview(await get<Page<ReviewCase>>(token,projectPath+"/datasets/"+id+"/review-queue",signal));});
  }
  function annotate(e: FormEvent) {
    e.preventDefault();
    void action(async signal=>{
      await post(token,projectPath+"/datasets/"+reviewVersion+"/cases/"+reviewCase+"/annotations",{rubric_sha256:rubric,decision,rationale,source_refs:["reviewer-inspected-source"],independence_attested:attestation},signal);
      setReview(await get<Page<ReviewCase>>(token,projectPath+"/datasets/"+reviewVersion+"/review-queue",signal));
      setRationale("");setAttestation(false);setMessage("Annotation recorded. Review provenance is retained.");
    });
  }
  function openCase(id: string) {
    setDetail(null);setSpans([]);
    void action(async signal=>{setDetail(await get<CaseDetail>(token,projectPath+"/cases/"+id,signal));});
  }
  function loadAudit(offset=0) {void action(async signal=>{setAudit(await get<Page<Audit>>(token,projectPath+"/audit?offset="+offset,signal));});}
  const tabs: Tab[] = ["Overview","Datasets","Experiments","Runs","Investigator","Release",...(canReview?["Review","Audit"] as Tab[]:[])];
  if(!token) return <main className="login"><div className="login-card"><div className="eyebrow">TRACEFAULT / V3</div><h1>Reliability workbench</h1><p className="muted">Inspect evidence. Separate execution from evaluation. Work in a scoped local session.</p><div className="notice">Development profile · synthetic fixtures only. No live provider or release authorization.</div><form onSubmit={connect}><label htmlFor="token">Bearer token</label><input id="token" type="password" autoComplete="off" required value={draftToken} onChange={e=>setDraftToken(e.target.value)} placeholder="Paste local demo token"/><button disabled={busy} type="submit">{busy?"Connecting…":"Connect"}</button></form>{error&&<p role="alert" className="error">{error}</p>}<p className="muted small">The token is held in memory only. Reloading or signing out clears it.</p></div></main>;
  return <div className="shell">
    <a className="skip" href="#main">Skip to content</a>
    <header className="top"><div className="brand"><span className="brand-mark" aria-hidden="true">T</span><div><strong>TraceFault</strong><span>Reliability workbench</span></div></div><div className="top-actions"><span className="tag neutral">LOCAL FIXTURE</span><button className="secondary" onClick={logout}>Sign out</button></div></header>
    <aside className="rail"><div className="project-box"><label htmlFor="project">Project</label><select id="project" value={projectId} disabled={busy} onChange={e=>changeProject(e.target.value)}><option value="">Select project</option>{projects.map(p=><option key={p.id} value={p.id}>{p.name} · {p.role}</option>)}</select>{access&&<span className="muted small">Server role: {access.role}</span>}</div><nav aria-label="Workbench">{tabs.map(t=><button key={t} aria-current={tab===t?"page":undefined} className={tab===t?"nav active":"nav"} disabled={!access||busy} onClick={()=>setTab(t)}>{t}</button>)}</nav><div className="rail-foot">No automatic merge or deployment.</div></aside>
    <main id="main" className="workspace" tabIndex={-1}>
      <div className="headline"><div><div className="eyebrow">EVIDENCE CONTROL PLANE</div><h1>{tab}</h1></div>{access&&<button className="secondary" disabled={busy} onClick={()=>void action(signal=>loadProject(projectId,signal))}>Refresh project</button>}</div>
      {error&&<div className="error" role="alert">{error}</div>}{message&&<div className="message" role="status">{message}</div>}{busy&&<div className="muted small" role="status">Loading from API…</div>}
      {!access?<Panel title="Choose a project">Only explicitly authorized projects are listed.</Panel>:<>
      {tab==="Overview"&&<>
        <div className="notice">This workbench executes a bounded synthetic fixture profile. Domain labs exist separately; live orchestration and release authorization are not enabled.</div>
        <div className="stats"><Stat label="Dataset versions on page" value={datasets.items.length}/><Stat label="Experiments on page" value={experiments.items.length}/><Stat label="Runs on page" value={runs.items.length}/><Stat label="Project role" value={access.role}/></div>
        <Panel title="Recent runs" description="Actual durable run records."><RunTable rows={runs.items} open={openRun} busy={busy}/></Panel>
        <Panel title="Evidence status"><p>No release decision is inferred from local fixture results. Open an individual run to inspect coverage, verdicts, trace and evidence.</p></Panel>
      </>}
      {tab==="Datasets"&&<>
        <Panel title="Sealed dataset versions"><div className="table-wrap"><table><thead><tr><th>Name</th><th>Domain</th><th>Version</th><th>SHA-256</th><th>Action</th></tr></thead><tbody>{datasets.items.map(d=><tr key={d.version_id}><td>{d.name}</td><td>{d.domain}</td><td>{d.version}</td><td><code>{d.content_sha256.slice(0,12)}…</code></td><td><button className="link-button" disabled={busy} onClick={()=>openVersion(d.version_id)}>Inspect</button></td></tr>)}</tbody></table>{!datasets.items.length&&<p className="empty">No sealed versions.</p>}</div><Pager page={datasets} disabled={busy} load={offset=>void action(async s=>setDatasets(await get<Page<Dataset>>(token,projectPath+"/datasets?offset="+offset,s)))}/></Panel>
        {version&&<Panel title={"Dataset "+version.version} description={version.sha256}>{canReview&&<button className="secondary" disabled={busy} onClick={()=>openVersion(version.version_id,true)}>Include hidden splits</button>}<div className="table-wrap"><table><thead><tr><th>Case</th><th>Split</th><th>Prompt</th><th>Expected outputs</th></tr></thead><tbody>{version.cases.map(c=><tr key={c.id}><td>{c.definition.case_key}</td><td>{c.definition.split}</td><td>{c.definition.prompt}</td><td><code>{JSON.stringify(c.definition.accepted_outputs)}</code></td></tr>)}</tbody></table></div></Panel>}
        {canExecute&&<Panel title="Publish demonstration dataset" description="Two independent expected labels; the fixed fixture returns 3 and 7. The default second label intentionally differs."><form className="form-grid" onSubmit={publish}><label>Dataset name<input required value={datasetName} onChange={e=>setDatasetName(e.target.value)} maxLength={120}/></label><label>Version<input required value={datasetVersion} onChange={e=>setDatasetVersion(e.target.value)}/></label><label>Expected sentinel three<input type="number" required value={label3} onChange={e=>setLabel3(e.target.value)}/></label><label>Expected sentinel seven<input type="number" required value={label7} onChange={e=>setLabel7(e.target.value)}/></label><button disabled={busy} type="submit">Publish dataset</button></form></Panel>}
      </>}
      {tab==="Experiments"&&<>
        <Panel title="Registered experiments"><div className="table-wrap"><table><thead><tr><th>Name</th><th>Profile</th><th>Dataset version</th></tr></thead><tbody>{experiments.items.map(e=><tr key={e.id}><td>{e.name}</td><td>{e.profile??"Existing profile"}</td><td><code>{e.dataset_version_id}</code></td></tr>)}</tbody></table>{!experiments.items.length&&<p className="empty">No experiments.</p>}</div><Pager page={experiments} disabled={busy} load={offset=>void action(async s=>setExperiments(await get<Page<Experiment>>(token,projectPath+"/experiments?offset="+offset,s)))}/></Panel>
        {canExecute?<><Panel title="Create experiment" description="FIXTURE execution · USD 0 provider budget · DEVELOPMENT split only."><form className="form-grid" onSubmit={buildExperiment}><label>Dataset version<select required value={selectedDataset} onChange={e=>setSelectedDataset(e.target.value)}><option value="">Select dataset</option>{datasets.items.map(d=><option key={d.version_id} value={d.version_id}>{d.name} · {d.version}</option>)}</select></label><label>Experiment name<input required value={experimentName} onChange={e=>setExperimentName(e.target.value)} maxLength={120}/></label><label>Seed<input type="number" required step="1" value={seed} onChange={e=>setSeed(e.target.value)}/></label><label>Experiment request key<input required value={expKey} onChange={e=>setExpKey(e.target.value)} pattern="[A-Za-z0-9._-]{1,128}" placeholder="Unique request key"/></label><button type="submit" disabled={busy}>Create experiment</button></form></Panel><Panel title="Submit durable run" description="Reuse the same request key to safely retry the same request."><form className="form-grid" onSubmit={submit}><label>Experiment<select required value={selectedExperiment} onChange={e=>setSelectedExperiment(e.target.value)}><option value="">Select experiment</option>{experiments.items.filter(e=>e.profile==="workbench-fixture").map(e=><option key={e.id} value={e.id}>{e.name}</option>)}</select></label><label>Run request key<input required value={runKey} onChange={e=>setRunKey(e.target.value)} pattern="[A-Za-z0-9._-]{1,128}"/></label><button type="submit" disabled={busy}>Submit run</button></form></Panel></>:<div className="notice">Read-only execution access. Your role cannot create or submit experiments.</div>}
      </>}
      {tab==="Runs"&&<>
        <Panel title="Runs"><RunTable rows={runs.items} open={openRun} busy={busy}/><Pager page={runs} disabled={busy} load={offset=>void action(async s=>setRuns(await get<Page<Run>>(token,projectPath+"/runs?offset="+offset,s)))}/></Panel>
        {run&&metrics&&<Panel title="Run details" description={run.run_id}><div className="inline"><Tag value={run.status}/><Tag value={run.mode}/><span className="muted">Revision {run.revision}</span><button className="secondary" disabled={busy} onClick={()=>openRun(run.run_id)}>Refresh run</button>{canExecute&&!terminal.has(run.status)&&<button className="danger" disabled={busy} onClick={()=>void action(async s=>{await post(token,projectPath+"/runs/"+run.run_id+"/cancel",{expected_revision:run.revision},s);await refreshRun(run.run_id,s);setMessage("Cancellation recorded.");})}>Cancel run</button>}</div><div className="stats"><Stat label="Assessment coverage" value={percent(metrics.assessment_coverage)}/><Stat label="Behavioral pass rate" value={percent(metrics.behavioral_pass_rate)}/><Stat label="PASS / FAIL" value={metrics.passed+" / "+metrics.failed}/><Stat label="Unassessed" value={metrics.unassessed}/><Stat label="Expected / recorded" value={(metrics.expected??"Unknown")+" / "+metrics.recorded}/><Stat label="Provider cost (USD)" value={metrics.cost_usd??"Unverified"}/></div><p className="muted small">Durable case counts, not evaluator adequacy or release approval.</p>{run.job&&<p>Worker: <Tag value={run.job.status}/> · Attempt {run.job.attempt}/{run.job.max_attempts}</p>}<div className="inline"><label className="inline">Case verdict<select value={filter} onChange={e=>setFilter(e.target.value)}>{["ALL","PASS","FAIL","INCONCLUSIVE","NOT_EVALUATED","ERROR"].map(v=><option key={v}>{v}</option>)}</select></label>{terminal.has(run.status)&&<button className="secondary" disabled={busy} onClick={()=>void action(async s=>{await download(token,projectPath+"/runs/"+run.run_id+"/evidence-index","evidence-index.jsonl",s);setMessage("Evidence index hash verified.");})}>Export evidence index</button>}</div><div className="table-wrap"><table><thead><tr><th>Case</th><th>Execution</th><th>Evaluation</th><th>Verdict</th><th>Retries</th><th>Action</th></tr></thead><tbody>{cases.items.filter(c=>filter==="ALL"||c.oracle_verdict===filter||c.evaluation_status===filter).map(c=><tr key={c.id}><td>{c.case_key}</td><td><Tag value={c.execution_status}/></td><td><Tag value={c.evaluation_status}/></td><td><Tag value={c.oracle_verdict}/></td><td>{c.retry_count}</td><td><button className="link-button" disabled={busy} onClick={()=>openCase(c.id)}>Open case</button></td></tr>)}</tbody></table>{!cases.items.length&&<p className="empty">No persisted cases yet.</p>}</div><Pager page={cases} disabled={busy} load={offset=>void action(async s=>setCases(await get<Page<Case>>(token,projectPath+"/runs/"+run.run_id+"/cases?offset="+offset,s)))}/></Panel>}
        {detail&&<Panel title="Case evidence" description={detail.id}><div className="inline"><Tag value={detail.oracle_verdict}/><Tag value={detail.evaluation_status}/><span>Latency: {detail.latency_ms??"Unverified"} ms</span></div>{canExecute&&run?.mode==="FIXTURE"&&run.status==="COMPLETED"&&detail.oracle_verdict==="FAIL"&&<button disabled={busy} onClick={()=>void action(async s=>{await post(token,projectPath+"/hypotheses",{case_execution_id:detail.id},s);setTab("Investigator");setMessage("Evidence-linked hypothesis created.");})}>Propose intervention</button>}{detail.missing_evidence.map((x,i)=><p className="notice" key={i}>{x.field}: {x.reason}</p>)}<h3>Artifacts</h3>{detail.evidence.map(e=><div className="evidence" key={e.id}><div><strong>{e.media_type}</strong> <Tag value={e.grade}/><code>{e.content_sha256}</code></div><button className="secondary" disabled={busy} onClick={()=>void action(async s=>{await download(token,projectPath+"/artifacts/"+e.id,e.id+".bin",s);setMessage("Artifact hash verified.");})}>Download artifact</button></div>)}<h3>Trace correlation</h3>{detail.correlation_ids.map(id=><div className="evidence" key={id}><code>{id}</code><button className="secondary" disabled={busy} onClick={()=>void action(async s=>setSpans(await get<Span[]>(token,projectPath+"/cases/"+detail.id+"/traces/"+id,s)))}>Load trace</button></div>)}{spans.length>0&&<div className="table-wrap"><table><thead><tr><th>Stage</th><th>Status</th><th>Duration (ms)</th><th>Evidence gaps</th></tr></thead><tbody>{spans.map(s=><tr key={s.id}><td>{s.parent_span_id?"↳ ":""}{s.stage}</td><td>{s.status}</td><td>{((s.end_ns-s.start_ns)/1e6).toFixed(3)}</td><td>{s.missing_evidence.join(", ")||"None"}</td></tr>)}</tbody></table></div>}</Panel>}
      </>}
      {tab==="Investigator"&&<Investigator key={projectId} token={token} path={projectPath} canExecute={canExecute} canReview={canReview} busy={busy} action={action} notify={setMessage}/>}
      {tab==="Release"&&<Release key={projectId} token={token} path={projectPath} canExecute={canExecute} canReview={canReview} busy={busy} action={action} notify={setMessage}/>}
      {tab==="Review"&&canReview&&<><Panel title="Reviewer queue" description="Access controlled by server role. Annotation is not automatic ground-truth approval."><label>Dataset version<select value={reviewVersion} disabled={busy} onChange={e=>openReview(e.target.value)}><option value="">Select dataset</option>{datasets.items.map(d=><option key={d.version_id} value={d.version_id}>{d.name} · {d.version}</option>)}</select></label>{reviewVersion&&<><div className="table-wrap"><table><thead><tr><th>Case</th><th>Split</th><th>Annotations</th><th>Action</th></tr></thead><tbody>{review.items.map(c=><tr key={c.id}><td>{c.case_key}</td><td>{c.split}</td><td>{c.annotation_count}</td><td><button className="link-button" disabled={busy} onClick={()=>setReviewCase(c.id)}>Select case</button></td></tr>)}</tbody></table></div><Pager page={review} disabled={busy} load={offset=>void action(async s=>setReview(await get<Page<ReviewCase>>(token,projectPath+"/datasets/"+reviewVersion+"/review-queue?offset="+offset,s)))}/></>}</Panel>{reviewCase&&<Panel title="Record independent annotation" description={reviewCase}><form className="form-grid" onSubmit={annotate}><label>Rubric SHA-256<input value={rubric} onChange={e=>setRubric(e.target.value)} required pattern="[a-f0-9]{64}"/></label><label>Decision<select value={decision} onChange={e=>setDecision(e.target.value)}>{["ACCEPT","REJECT","UNCERTAIN"].map(x=><option key={x}>{x}</option>)}</select></label><label className="wide">Rationale<textarea required value={rationale} onChange={e=>setRationale(e.target.value)}/></label><label className="wide inline"><input type="checkbox" required checked={attestation} onChange={e=>setAttestation(e.target.checked)}/>I independently inspected the source and rubric.</label><button disabled={busy} type="submit">Record annotation</button></form></Panel>}</>}
      {tab==="Audit"&&canReview&&<Panel title="Audit events" description="Scoped event metadata; no secret values or raw payloads."><button className="secondary" disabled={busy} onClick={()=>loadAudit()}>Load audit events</button><div className="table-wrap"><table><thead><tr><th>Action</th><th>Correlation ID</th><th>UTC timestamp</th></tr></thead><tbody>{audit.items.map(a=><tr key={a.id}><td>{a.action}</td><td><code>{a.correlation_id}</code></td><td>{new Date(a.created_at).toISOString()}</td></tr>)}</tbody></table></div><Pager page={audit} disabled={busy} load={loadAudit}/></Panel>}
      </>}
    </main>
  </div>;
}
function RunTable({ rows, open, busy }: { rows: Run[]; open: (id:string)=>void; busy:boolean }) {
  return <div className="table-wrap"><table><thead><tr><th>Run</th><th>Status</th><th>Mode</th><th>Revision</th><th>Action</th></tr></thead><tbody>{rows.map(r=><tr key={r.run_id}><td><code>{r.run_id}</code></td><td><Tag value={r.status}/></td><td>{r.mode}</td><td>{r.revision}</td><td><button className="link-button" disabled={busy} onClick={()=>open(r.run_id)}>Open run</button></td></tr>)}</tbody></table>{!rows.length&&<p className="empty">No runs recorded.</p>}</div>;
}
