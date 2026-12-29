import "./pilot.css"
import PilotDevices from "./pilot-devices"
import Distribution from "./pilot-distribution"
import { Compass, RefreshCw, Check, Users } from "lucide-react"
import { useEffect, useState } from "react"
import { api, request } from "@/lib/api"

type Values = Record<string, string>
type Profile = {id:number, email:string, revision:string, fields?:{same?:boolean, home?:string, name?:string} & Record<string,string | boolean>}
type Index = {defaults:{version:string, values:Values}, accounts:Profile[]}
type Draft = {values:Values,source:string,filename:string,reusable:boolean,model:boolean,warnings:string[],mismatch:boolean}
async function readPdf(file?:File){
  if(!file?.size) return ""
  if(file.size>2097152) throw Error("Choose a PDF up to 2 MB.")
  return new Promise<string>((resolve,reject)=>{
    const reader = new FileReader()
    reader.onload=()=>resolve(String(reader.result).split(",")[1])
    reader.onerror=()=>reject(Error("Cannot read PDF"))
    reader.readAsDataURL(file)
  })
}
type Wait = {attempt:string,email:string,employer:string,title:string,ready:boolean,status:string,messageId:number|null}
const labels:Values = {authorized:"Authorized to work in the US", unrestricted:"All US employers, full time", sponsor:"Needs visa sponsorship", languages:"Spoken languages", english:"English proficiency", salary:"Annual salary range (USD)", notice:"Notice period", remote:"Remote", hybrid:"Hybrid", onsite:"On site", relocation:"Relocation"}
const contacts:Values = {name:"Full name", phone:"Phone", address:"Mailing address", linkedin:"LinkedIn", github:"GitHub", website:"Website", portfolio:"Portfolio"}

export default function Pilot(){
  const [index,setIndex] = useState<Index>()
  const [id,select] = useState(0)
  const [status,say] = useState("")
  const [busy,setBusy] = useState(false)
  const [waits,setWaits] = useState<Wait[]>([])
  const [offline,setOffline] = useState(false)
  const [same,setSame] = useState(false)
  const person = index?.accounts.find(a=>a.id===id)
  const [file,setFile] = useState<File>()
  const [draft,setDraft] = useState<Draft>()
  const [edits,setEdits] = useState<Values>({})
  const [reuse,setReuse] = useState(false)
  const [loading,setLoading] = useState(false)
  const [error,setError] = useState("")
  const [retry,refresh] = useState(0)
  function reset(){
    setDraft(undefined); setFile(undefined); setReuse(false); setError(""); setEdits({})
  }
  useEffect(()=>{
    if(!person) return
    const controller = new AbortController()
    const signal = controller.signal
    setLoading(true); setError(""); setDraft(undefined); setReuse(false)
    async function extract(p:Profile){
      try{
        const pdf = await readPdf(file)
        if(signal.aborted) return
        const data = await request<Draft>("/api/pilot/profiles/"+p.id+"/suggest",{
          method:"POST",signal,body:JSON.stringify({email:p.email,revision:p.revision,pdf})
        })
        if(signal.aborted) return
        setDraft(data); setReuse(data.reusable && !p.revision)
      }catch(e){
        if(!signal.aborted) setError(e instanceof Error?e.message:"Could not read profile.")
      }finally{if(!signal.aborted) setLoading(false)}
    }
    extract(person)
    return ()=>controller.abort()
  },[person,file,retry])
  const suggestions = draft?.values ?? {}
  const original = (k:string)=>String(person?.fields?.[k] || index?.defaults.values[k] || "")
  const current = (k:string)=>edits[k] ?? (original(k) || suggestions[k] || "")
  function update(k:string,v:string){
    setEdits(prev=>({...prev,[k]:v}))
  }
  const conflicts = Object.keys(suggestions).filter(k=>original(k) && original(k)!==suggestions[k] && current(k)!==suggestions[k])
  async function load(){
    setIndex(await request<Index>("/api/pilot/profiles"))
  }
  useEffect(()=>{
    load().catch(()=>say("Unable to load profiles. Reload Settings."))
    let active = true
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function poll(){
      try {
        const result = await request<Wait[]>("/api/pilot/waits",{signal:controller.signal,cache:"no-store"})
        if(active){setWaits(result); setOffline(false)}
      } catch { if(active){setOffline(true); setWaits([])} }
      if(active) timer = setTimeout(poll,5000)
    }
    poll()
    return ()=>{active=false;controller.abort();clearTimeout(timer)}
  },[])
  const configured = index?.accounts.filter(a=>a.revision).length ?? 0
  function contact(k:string){
    return <label key={k}>{contacts[k]}
      <input name={k} required={["name","address"].includes(k)} readOnly={k==="name" && !!person?.revision}
        placeholder={k==="address"?"Street, city, state and ZIP":k==="name"||k==="phone"?undefined:"https://"}
        value={current(k)} onChange={e=>update(k,e.target.value)}/>
      {suggestions[k] && current(k)===suggestions[k] && !original(k) && <small>From profile or résumé</small>}
    </label>
  }
  return <section id="pilot" className="settings-section pilot-panel">
    <div className="settings-section-title"><span className="section-symbol"><Compass size={18}/></span>
      <div><h2>Bid Pilot</h2><p>Keep this tab open while applying. Choose which collected links go to bidder sheets. Apply queues stay local.</p></div>
    </div>
    <div className="pilot-card">
    {index && <PilotDevices/>}
    {index && <div className="pilot-picker">
      <label htmlFor="pilot-person">Editing</label>
      <span><Users size={14}/> {configured} of {index.accounts.length} profiles set up</span>
      <select id="pilot-person" aria-label="Pilot profile" disabled={busy} value={id} onChange={e=>{
        reset(); setLoading(false); select(Number(e.target.value)); setSame(index.accounts.find(a=>a.id===Number(e.target.value))?.fields?.same ?? false); say("")
      }}>
        <option value="0">Global answers</option>
        <optgroup label="Applicants">{index.accounts.map(a=><option key={a.id} value={a.id}>{a.fields?.name || "Set up"} · {a.email}</option>)}</optgroup>
      </select>
    </div>}
    {!index && !status && <p role="status">Loading your workspace…</p>}
    {person?.revision && <Distribution key={person.id+person.revision} person={person}/>}
    {offline && <p role="alert">Inbox alerts unavailable. Check your mail manually.</p>}
    <div aria-live="polite">{waits.map(w=><article className="pilot-verification" key={w.attempt}>
      <strong>{w.employer} · {w.title || "Application"}</strong>
      <div>{w.email}</div>
      {w.ready && w.messageId ? <a target="_blank" rel="noopener noreferrer" href={`/api/pilot/waits/${w.attempt}/message/${w.messageId}`}>Open matching email ↗</a>
        : <span>{w.status==="review"?"Match uncertain. Check the inbox manually.":"Waiting for verification email…"}</span>}
      <small>Check the sender and enter the code in the employer tab.</small>
    </article>)}</div>
    {index && <>
    {!index.accounts.length && <p>Connect an applicant mailbox to add a profile.</p>}
    {person && <aside aria-live="polite">
      <strong>{loading?"Reading profile and résumé…":draft?.model?"Local model review":"Profile and résumé"}</strong>
      {draft && <span>{Object.keys(suggestions).length} details found. Review the suggested values before saving.</span>}
      {error && <span role="alert">{error} You can still enter details manually.</span>}
      {draft?.warnings.map(w=><span key={w}>{w}</span>)}
      {conflicts.map(k=><div key={k}>{contacts[k] || labels[k] || "Home address"} · Found {suggestions[k]}. Kept existing value.{" "}
        {!(k==="name" && person.revision) && <button type="button" onClick={()=>update(k,suggestions[k])}>Use suggestion</button>}</div>)}
      <button type="button" disabled={loading||busy} onClick={()=>refresh(v=>v+1)}><RefreshCw size={14}/> Read profile again</button>
    </aside>}
    <form key={id+"-"+(person?.revision ?? index.defaults.version)} onSubmit={async e=>{
      e.preventDefault()
      if (busy || loading || draft?.mismatch || (id && !person)) return
      const form = new FormData(e.currentTarget)
      const get = (k:string)=>String(form.get(k)??"").trim()
      setBusy(true);say("Saving…")
      try {
        if(person){
          const file = form.get("pdf") as File
          const pdf = await readPdf(file)
          const fields = {...Object.fromEntries(Object.keys(contacts).map(k=>[k,get(k)])),same,home:same?"":get("home")}
          await api.post("/api/pilot/profiles/"+id,{fields,pdf,revision:person.revision,email:person.email,source:draft?.source,defaultsVersion:index.defaults.version,useAccountResume:reuse && !pdf})
        }else await api.post("/api/pilot/defaults",{version:index.defaults.version,values:Object.fromEntries(Object.keys(labels).map(k=>[k,get(k)]))})
        await load()
        reset()
        say("Saved. Choose Sync now in Pilot.")
      }catch(error){say(error instanceof Error?error.message:"Could not save.")}
      finally{setBusy(false)}
    }}>
      {person && <>
        <fieldset><legend>Contact details</legend>
          <div className="pilot-pair">{contact("name")}{contact("phone")}</div>
          {contact("address")}
          <label className="pilot-check"><input type="checkbox" name="same" checked={same} onChange={event=>setSame(event.target.checked)}/>Residence matches mailing address</label>
          {!same && <label>Home address<input name="home" placeholder="Leave blank for manual review" value={current("home")} onChange={e=>update("home",e.target.value)}/></label>}
        </fieldset>
        <fieldset><legend>Professional links</legend>
          <div className="pilot-pair">{["linkedin","github","website","portfolio"].map(contact)}</div>
        </fieldset>
        <fieldset><legend>Résumé</legend>
        {draft?.reusable && !file && <label className="pilot-check"><input type="checkbox" checked={reuse} onChange={e=>setReuse(e.target.checked)}/> Use account résumé · {draft.filename}</label>}
        {draft?.filename && !draft.reusable && !file && <span>Check {draft.filename} or attach a matching PDF up to 2 MB.</span>}
        <label>{person.revision?"Replace résumé (optional)":"Résumé"} · PDF up to 2 MB<input type="file" name="pdf" accept=".pdf" required={!person.revision && !reuse} onChange={e=>{setDraft(undefined);setReuse(false);setFile(e.target.files?.[0])}}/></label>
        </fieldset>
      </>}
      {!person && <>
        <p>These answers apply to all applicants. Leave a field blank for manual review.</p>
        {[
          {title:"Work eligibility",keys:["authorized","unrestricted","sponsor"]},
          {title:"Language and availability",keys:["languages","english","salary","notice"]},
          {title:"Work preferences",keys:["remote","hybrid","onsite","relocation"]},
        ].map(group=><fieldset key={group.title}><legend>{group.title}</legend>
          {group.keys.map(k=><label className="pilot-answer" key={k}>{labels[k]}
            {["languages","english","salary"].includes(k)
              ? <input name={k} placeholder={k==="salary"?"170000 - 230000":"Manual review"} value={current(k)} onChange={e=>update(k,e.target.value)}/>
              : <select name={k} value={current(k)} onChange={e=>update(k,e.target.value)}><option value="">Manual review</option>
                {(k==="notice"?["1 week","2 weeks","3 weeks","4 weeks"]:["Yes","No"]).map(v=><option key={v}>{v}</option>)}</select>}
          </label>)}
        </fieldset>)}
      </>}
      <div className="pilot-save">
        <span role="status">{status || (person?"Global answers apply automatically.":"Shared across connected browsers.")}</span>
        <button type="submit" disabled={busy||loading||!!draft?.mismatch}><Check size={16}/>{busy?"Saving…":person?"Save profile":"Save global answers"}</button>
      </div>
    </form></>}
    {!index && <p role="alert">{status}</p>}
    </div>
  </section>
}
