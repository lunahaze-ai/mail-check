import { useEffect, useState } from "react"
import { api, request } from "@/lib/api"

type Values = Record<string, string>
type Profile = {id:number, email:string, revision:string, fields?:{same?:boolean, home?:string, name?:string} & Record<string,string | boolean>, overrides?:Values}
type Index = {defaults:{version:string, values:Values}, accounts:Profile[]}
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
    {index && <><select aria-label="Pilot profile" disabled={busy} value={id} onChange={e=>{select(Number(e.target.value));setSame(index.accounts.find(a=>a.id===Number(e.target.value))?.fields?.same ?? false);say("")}}>
      <option value="0">Global answers</option>
      {index.accounts.map(a=><option key={a.id} value={a.id}>{a.fields?.name || "Set up"} · {a.email}</option>)}
    </select>
    {!index.accounts.length && <p>Connect an applicant mailbox to add a profile.</p>}
    <form key={id+"-"+(person?.revision ?? index.defaults.version)} style={{display:"grid",gap:12,marginTop:16}} onSubmit={async e=>{
      e.preventDefault()
      if (busy || (id && !person)) return
      const form = new FormData(e.currentTarget)
      const get = (k:string)=>String(form.get(k)??"").trim()
      setBusy(true);say("Saving…")
      try {
        const answers = Object.fromEntries(Object.keys(labels).filter(k=>!person || form.has("override-"+k)).map(k=>[k,get(k)]))
        if(person){
          const file = form.get("pdf") as File
          if(file.size>2097152) throw Error("Choose a PDF under 2 MB.")
          const pdf = file.size ? await new Promise<string>((resolve,reject)=>{
            const reader = new FileReader()
            reader.onload=()=>resolve(String(reader.result).split(",")[1])
            reader.onerror=()=>reject(Error("Cannot read PDF"))
            reader.readAsDataURL(file)
          }) : ""
          const fields = {...Object.fromEntries(Object.keys(contacts).map(k=>[k,get(k)])),same,home:same?"":get("home")}
          await api.post("/api/pilot/profiles/"+id,{fields,overrides:answers,pdf,revision:person.revision,email:person.email})
        }else await api.post("/api/pilot/defaults",{version:index.defaults.version,values:answers})
        await load()
        say("Saved. Refresh Pilot before starting new applications.")
      }catch(error){say(error instanceof Error?error.message:"Could not save.")}
      finally{setBusy(false)}
    }}>
      {person && <>
        {Object.entries(contacts).map(([k,title])=><label key={k}>{title}<input style={{width:"100%"}} name={k} required={["name","address"].includes(k)} readOnly={k==="name" && !!person.revision} defaultValue={String(person.fields?.[k] ?? "")}/></label>)}
        <label><input type="checkbox" name="same" checked={same} onChange={event=>setSame(event.target.checked)}/> Residence matches mailing address</label>
        {!same && <label>Home address (leave blank for manual review)<input style={{width:"100%"}} name="home" defaultValue={person.fields?.home ?? ""}/></label>}
        <label>{person.revision?"Replace résumé (optional)":"Résumé"} · PDF up to 2 MB<input type="file" name="pdf" accept=".pdf" required={!person.revision}/></label>
        <h3>Individual answers</h3><p>Check Override to replace a shared answer. Leave unchecked to inherit.</p>
      </>}
      {Object.entries(labels).map(([k,label])=><div key={k}>
        {person && <label><input type="checkbox" name={"override-"+k} defaultChecked={k in values}/> Override · </label>}
        <label>{label} {["languages","english","salary"].includes(k)
          ? <input name={k} defaultValue={values[k]??index.defaults.values[k]??""}/>
          : <select name={k} defaultValue={values[k]??index.defaults.values[k]??""}><option value="">Manual review</option>
            {(k==="notice"?["1 week","2 weeks","3 weeks","4 weeks"]:["Yes","No"]).map(v=><option key={v}>{v}</option>)}</select>}</label>
      </div>)}
      <button type="submit" disabled={busy}>Confirm and save</button>
    </form></>}
    <p role="status">{status}</p>
  </section>
}
