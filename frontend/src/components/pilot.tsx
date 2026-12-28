import { useEffect, useState } from "react"
import { api, request } from "@/lib/api"

type Values = Record<string, string>
type Profile = {id:number, email:string, revision:string, fields?:{same?:boolean, home?:string, name?:string} & Record<string,string | boolean>, overrides?:Values}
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
type Wait = {email:string, employer:string, ready:boolean}
const labels:Values = {authorized:"Authorized to work in the US", unrestricted:"All US employers, full time", sponsor:"Needs visa sponsorship", languages:"Spoken languages", english:"English proficiency", salary:"Annual USD range (170000-230000)", notice:"Notice period", remote:"Remote", hybrid:"Hybrid", onsite:"On site", relocation:"Relocation"}
const contacts:Values = {name:"Full name", phone:"Phone", address:"Mailing address (street, city, TX 77036)", linkedin:"LinkedIn", github:"GitHub", website:"Website", portfolio:"Portfolio"}

export default function Pilot(){
  const [index,setIndex] = useState<Index>()
  const [id,select] = useState(0)
  const [status,say] = useState("")
  const [busy,setBusy] = useState(false)
  const [waits,setWaits] = useState<Wait[]>([])
  const [offline,setOffline] = useState(false)
  const [same,setSame] = useState(false)
  const person = index?.accounts.find(a=>a.id===id)
  const values = person ? person.overrides ?? {} : index?.defaults.values ?? {}
  const [file,setFile] = useState<File>()
  const [draft,setDraft] = useState<Draft>()
  const [edits,setEdits] = useState<Values>({})
  const [overrides,setOverrides] = useState<Record<string,boolean>>({})
  const [reuse,setReuse] = useState(false)
  const [loading,setLoading] = useState(false)
  const [error,setError] = useState("")
  const [retry,refresh] = useState(0)
  function reset(){
    setDraft(undefined); setFile(undefined); setReuse(false); setError(""); setEdits({}); setOverrides({})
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
  const original = (k:string)=>String(person?.fields?.[k] || values[k] || index?.defaults.values[k] || "")
  const inherited = (k:string)=>k in labels && (k in values || Boolean(index?.defaults.values[k]))
  const proposed = (k:string)=>inherited(k) ? original(k) : original(k) || suggestions[k] || ""
  const current = (k:string)=>edits[k] ?? proposed(k)
  const override = (k:string)=>overrides[k] ?? (k in values || (!inherited(k) && !!suggestions[k]))
  function update(k:string,v:string){
    setEdits(prev=>({...prev,[k]:v}))
    if(person && k in labels) setOverrides(prev=>({...prev,[k]:true}))
  }
  const conflicts = Object.keys(suggestions).filter(k=>original(k) && original(k)!==suggestions[k] && current(k)!==suggestions[k])
  async function load(){
    setIndex(await request<Index>("/api/pilot/profiles"))
  }
  useEffect(()=>{
    load().catch(()=>say("Unable to load profiles. Reload Settings."))
    let active = true
    async function poll(){
      try {
        const result = await request<Wait[]>("/api/pilot/waits")
        if(active){setWaits(result); setOffline(false)}
      } catch { if(active){setOffline(true); setWaits([])} }
    }
    poll()
    const timer = setInterval(poll,15000)
    return ()=>{active=false;clearInterval(timer)}
  },[])
  return <section id="pilot" className="settings-section">
    <h2>Bid Pilot</h2>
    <p>Keep OfferPath open while applying. Job links and queues stay on this laptop.</p>
    {offline && <p role="alert">Inbox alerts unavailable. Check your mail manually.</p>}
    <div aria-live="polite">{waits.map((w,i)=><p key={i}><strong>{w.employer || "Application"} · {w.email}</strong> — {w.ready?"Possible verification email found":"Check inbox for verification"}. Review the sender and enter the code in the employer tab.</p>)}</div>
    {index && <><select aria-label="Pilot profile" disabled={busy} value={id} onChange={e=>{reset(); setLoading(false); select(Number(e.target.value));setSame(index.accounts.find(a=>a.id===Number(e.target.value))?.fields?.same ?? false);say("")}}>
      <option value="0">Global answers</option>
      {index.accounts.map(a=><option key={a.id} value={a.id}>{a.fields?.name || "Set up"} · {a.email}</option>)}
    </select>
    {!index.accounts.length && <p>Connect an applicant mailbox to add a profile.</p>}
    {person && <aside aria-live="polite" style={{padding:"12px 0",display:"grid",gap:8}}>
      <strong>{loading?"Reading profile and résumé…":draft?.model?"Local model review":"Profile and résumé"}</strong>
      {draft && <span>{Object.keys(suggestions).length} details found. Review the suggested values before saving.</span>}
      {error && <span role="alert">{error} You can still enter details manually.</span>}
      {draft?.warnings.map(w=><span key={w}>{w}</span>)}
      {conflicts.map(k=><div key={k}>{contacts[k] || labels[k] || "Home address"} · Found {suggestions[k]}. Kept existing value.{" "}
        {!(k==="name" && person.revision) && <button type="button" onClick={()=>update(k,suggestions[k])}>Use suggestion</button>}</div>)}
      <button type="button" disabled={loading||busy} onClick={()=>refresh(v=>v+1)}>Read profile again</button>
    </aside>}
    <form key={id+"-"+(person?.revision ?? index.defaults.version)} style={{display:"grid",gap:12,marginTop:16}} onSubmit={async e=>{
      e.preventDefault()
      if (busy || loading || draft?.mismatch || (id && !person)) return
      const form = new FormData(e.currentTarget)
      const get = (k:string)=>String(form.get(k)??"").trim()
      setBusy(true);say("Saving…")
      try {
        const answers = Object.fromEntries(Object.keys(labels).filter(k=>!person || form.has("override-"+k)).map(k=>[k,get(k)]))
        if(person){
          const file = form.get("pdf") as File
          const pdf = await readPdf(file)
          const fields = {...Object.fromEntries(Object.keys(contacts).map(k=>[k,get(k)])),same,home:same?"":get("home")}
          await api.post("/api/pilot/profiles/"+id,{fields,overrides:answers,pdf,revision:person.revision,email:person.email,source:draft?.source,defaultsVersion:index.defaults.version,useAccountResume:reuse && !pdf})
        }else await api.post("/api/pilot/defaults",{version:index.defaults.version,values:answers})
        await load()
        reset()
        say("Saved. Refresh Pilot before starting new applications.")
      }catch(error){say(error instanceof Error?error.message:"Could not save.")}
      finally{setBusy(false)}
    }}>
      {person && <>
        {Object.entries(contacts).map(([k,title])=><label key={k}>{title}<input style={{width:"100%"}} name={k} required={["name","address"].includes(k)} readOnly={k==="name" && !!person.revision} value={current(k)} onChange={e=>update(k,e.target.value)}/>{suggestions[k] && current(k)===suggestions[k] && !original(k) && <small>From profile or résumé</small>}</label>)}
        <label><input type="checkbox" name="same" checked={same} onChange={event=>setSame(event.target.checked)}/> Residence matches mailing address</label>
        {!same && <label>Home address (leave blank for manual review)<input style={{width:"100%"}} name="home" value={current("home")} onChange={e=>update("home",e.target.value)}/></label>}
        {draft?.reusable && !file && <label><input type="checkbox" checked={reuse} onChange={e=>setReuse(e.target.checked)}/> Use account résumé · {draft.filename}</label>}
        {draft?.filename && !draft.reusable && !file && <span>Check {draft.filename} or attach a matching PDF up to 2 MB.</span>}
        <label>{person.revision?"Replace résumé (optional)":"Résumé"} · PDF up to 2 MB<input type="file" name="pdf" accept=".pdf" required={!person.revision && !reuse} onChange={e=>{setDraft(undefined);setReuse(false);setFile(e.target.files?.[0])}}/></label>
        <h3>Individual answers</h3><p>Check Override to replace a shared answer. Leave unchecked to inherit.</p>
      </>}
      {Object.entries(labels).map(([k,label])=><div key={k}>
        {person && <label><input type="checkbox" name={"override-"+k} checked={override(k)} onChange={e=>setOverrides({...overrides,[k]:e.target.checked})}/> Override · </label>}
        <label>{label} {["languages","english","salary"].includes(k)
          ? <input name={k} value={current(k)} onChange={e=>update(k,e.target.value)}/>
          : <select name={k} value={current(k)} onChange={e=>update(k,e.target.value)}><option value="">Manual review</option>
            {(k==="notice"?["1 week","2 weeks","3 weeks","4 weeks"]:["Yes","No"]).map(v=><option key={v}>{v}</option>)}</select>}</label>
        {person && suggestions[k] && !inherited(k) && current(k)===suggestions[k] && <small>From profile or résumé</small>}
      </div>)}
      <button type="submit" disabled={busy||loading||!!draft?.mismatch}>Confirm and save</button>
    </form></>}
    <p role="status">{status}</p>
  </section>
}
