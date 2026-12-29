import {useEffect,useState} from "react"
import {request} from "@/lib/api"

const labels = {"one-page":"One-page",complex:"Complex"} as const
type Category = keyof typeof labels
type Settings = {enabled:boolean,also?:string[]} & Record<Category,number[]>
type Config = {recipients:{key:string,name:string,email:string,categories:Category[]}[],version:string,today:string,settings:Settings,tabs:{id:number,bidder:string,title:string}[],
  stats:{category:Category,status:string,tab:number|null,total:number}[]}
type Profile = {id:number,email:string,revision:string}

export default function Distribution({person}:{person:Profile}){
  const [data,setData]=useState<Config>()
  const [settings,setSettings]=useState<Settings>()
  const [busy,setBusy]=useState(false)
  const [message,say]=useState("")
  const [refresh,reload]=useState(0)
  const path="/api/pilot/sheets/"+person.id
  function load(action:string, signal?:AbortSignal){
    return request<Config>(path,{method:"POST",signal,headers:{"Content-Type":"application/json"},
      body:JSON.stringify({action,revision:person.revision,email:person.email,version:data?.version,settings})})
  }
  useEffect(()=>{
    const controller=new AbortController()
    setData(undefined)
    say("Loading sheets…")
    load("list",controller.signal).then(result=>{
      if(controller.signal.aborted)return
      setData(result);setSettings(result.settings);say("")
    }).catch(()=>{if(!controller.signal.aborted)say("Could not load sheets. Refresh the applicant and try again.")})
    return ()=>controller.abort()
  },[person.id,person.revision,refresh])
  async function save(){
    setBusy(true)
    try{
      const result=await load("save")
      setData(result);setSettings(result.settings);say("Distribution saved for connected browsers.")
    }catch{say("Changes were not confirmed. Reload sheets and check assignments.")}
    finally{setBusy(false)}
  }
  const keys = Object.keys(labels) as Category[]
  const dirty = JSON.stringify(settings)!==JSON.stringify(data?.settings)
  const total = data?.stats.reduce((n,s)=>n+(s.status==="distributed"?s.total:0),0) || 0
  const missing = settings?.also?.filter(k=>!data?.recipients.some(r=>r.key===k && r.categories.length)) || []
  const invalid = settings && keys.some(k=>settings[k].some(id=>!data?.tabs.some(t=>t.id===id)))
  const empty = settings?.enabled && !keys.some(k=>settings[k].length)
  function toggle(k:Category,id:number){
    if(!settings)return
    const ids=settings[k]
    setSettings({...settings,[k]:ids.includes(id)?ids.filter(i=>i!==id):[...ids,id]})
    say("")
  }
  return <details className="pilot-distribution">
    <summary>Sheet distribution <span>{dirty?"Unsaved changes":!data?"":data.settings.enabled?total+" sent today":"Local only"}</span></summary>
    {data && settings && <fieldset disabled={busy}>
      <label><input type="checkbox" checked={settings.enabled} onChange={e=>{setSettings({...settings,enabled:e.target.checked});say("")}}/> Distribute new links</label>
      {settings.enabled && <>
        {!data.tabs.length ? <p>Assign this mailbox to a bidder and create a sheet in Job sourcing.</p> : <>
          <p>Accepted links split evenly within each category. Counts reset at midnight in Chicago.</p>
          <table>
            <thead><tr><th scope="col">Bidder sheet</th><th scope="col">One-page</th><th scope="col">Complex</th></tr></thead>
            <tbody>{data.tabs.map(t=><tr key={t.id}>
              <th scope="row">{t.bidder}<small>{t.title}</small></th>
              {keys.map(k=><td key={k}><label>
                <input type="checkbox" aria-label={t.bidder+" "+t.title+" "+labels[k]} checked={settings[k].includes(t.id)} onChange={()=>toggle(k,t.id)}/>
                <small>{data.stats.find(s=>s.tab===t.id&&s.category===k&&s.status==="distributed")?.total || 0}</small>
              </label></td>)}
            </tr>)}</tbody>
          </table>
          {empty && <p>Choose at least one sheet. Unselected categories stay local.</p>}
        </>}
        {!!data.recipients.length && <div className="pilot-others">
          <strong>Also collect for</strong>
          <p>Each applicant uses their own filters and sheets for shared categories.</p>
          {data.recipients.map(r=><label key={r.key}>
            <input type="checkbox" checked={!!settings.also?.includes(r.key)}
              disabled={!r.categories.length && !settings.also?.includes(r.key)}
              onChange={e=>{say("");setSettings({...settings,also:e.target.checked?[...(settings.also||[]),r.key]:settings.also?.filter(k=>k!==r.key)})}}/>
            <span>{r.name}<small>{r.email}</small></span>
            <small>{r.categories.map(k=>labels[k]).join(" + ")||"Set up sheets first"}</small>
          </label>)}
        </div>}
      </>}
      {(invalid||!!missing.length) && <button type="button" onClick={()=>setSettings({...settings,
        "one-page":settings["one-page"].filter(id=>data.tabs.some(t=>t.id===id)),
        complex:settings.complex.filter(id=>data.tabs.some(t=>t.id===id)),
        also:settings.also?.filter(k=>!missing.includes(k))})}>Remove unavailable destinations</button>}
    </fieldset>}
    <div className="pilot-save">
      <span role="status">{message}</span>
      <button type="button" className="secondary" disabled={busy} onClick={()=>dirty?(setSettings(data?.settings),say("")):reload(refresh+1)}>{dirty?"Discard changes":"Refresh"}</button>
      {dirty && <button type="button" disabled={busy||empty||invalid||!!missing.length} onClick={save}>{busy?"Saving…":"Save changes"}</button>}
    </div>
  </details>
}
