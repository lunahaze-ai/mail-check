import {useState} from "react"
import {request} from "@/lib/api"

type Device={id:string,name:string,created:number,expires:number}

export default function PilotDevices(){
  const [devices,setDevices]=useState<Device[]>([])
  const [busy,setBusy]=useState(false)
  const [message,setMessage]=useState("")
  async function refresh(id?:string){
    if(busy)return
    setBusy(true)
    try {
      const list=await request<Device[]>("/api/pilot/devices",id?{
        method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"revoke",id})
      }:{})
      setDevices(list)
      setMessage(id?"Device access revoked.":list.length?"":"No devices connected.")
    }catch{setMessage("Could not confirm device status. Refresh and try again.")}
    finally{setBusy(false)}
  }
  return <details className="pilot-distribution" onToggle={e=>{if(e.currentTarget.open)void refresh()}}>
    <summary>Connected devices</summary>
    <p>In Pilot, open Apply → OfferPath sync → Connect this PC. All Pilot browsers on that Windows account can sync this workspace for one year, even after sign-out.</p>
    {devices.map(d=><div className="pilot-save" key={d.id}>
      <span>{d.name} · {d.id.slice(-6)}<small>Connected {new Date(d.created*1000).toLocaleString()} · Expires {new Date(d.expires*1000).toLocaleDateString()}</small></span>
      <button type="button" className="secondary" disabled={busy} onClick={()=>refresh(d.id)}>Revoke access</button>
    </div>)}
    <div className="pilot-save"><span role="status">{busy?"Checking…":message}</span>
      <button type="button" disabled={busy} className="secondary" onClick={()=>refresh()}>Refresh</button></div>
  </details>
}
