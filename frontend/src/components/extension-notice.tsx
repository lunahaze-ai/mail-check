import {useEffect,useState} from "react"
import {Download, X} from "lucide-react"
import {newerExtension} from "../lib/extension-version"
import {version} from "../../package.json"

export function ExtensionNotice() {
  const [latest,setLatest] = useState(version)
  const [installed,setInstalled] = useState<string>()
  const [ready,setReady] = useState(false)
  const [hidden,setHidden] = useState("")
  useEffect(()=>{
    const receive=(event:MessageEvent)=>{
      if(event.origin!==location.origin || event.source!==window || event.data?.type!=="offerpath:extension-version") return
      const value=event.data.version
      if(typeof value==="string" && newerExtension(value,"0.0.0")) setInstalled(value)
    }
    let live=true
    const check=async()=>{
      if(document.hidden) return
      window.postMessage({type:"offerpath:check-extension"},location.origin)
      try {
        const response=await fetch("/api/auth/session",{cache:"no-store"})
        const value=response.headers.get("X-OfferPath-Extension-Version")
        if(live && response.ok && value && newerExtension(value,"0.0.0")) setLatest(value)
      } catch { /* The bundled version is still available. */ }
    }
    window.addEventListener("message",receive)
    void check()
    const timer=window.setInterval(check,300000)
    const delay=window.setTimeout(()=>setReady(true),2500)
    return ()=>{
      live=false
      window.removeEventListener("message",receive)
      window.clearInterval(timer)
      window.clearTimeout(delay)
    }
  },[])
  const key="offerpath-extension-notice-"+latest+"-"+(installed || "unknown")
  if(installed ? !newerExtension(latest,installed) : !ready) return null
  if(hidden===key) return null
  try { if ((installed ? sessionStorage : localStorage).getItem(key)) return null } catch { /* storage restricted */ }
  return <div className="extension-notice" role="status">
    <Download size={16} aria-hidden="true"/>
    <div><strong>{installed ? "Bidder extension update available" : "Bidder extension v"+latest+" is available"}</strong>
      <div>{installed ? "Installed v"+installed+" · " : "Connect the extension to check your version. "}
        Finish open jobs before replacing the extension files and reloading in Chrome.</div>
    </div>
    <a download href="/downloads/offerpath-confirmation-chrome.zip">Download v{latest}</a>
    <button type="button" aria-label="Dismiss extension notice" onClick={()=>{
      setHidden(key)
      try { (installed ? sessionStorage : localStorage).setItem(key,"1") } catch { /* in-memory dismissal */ }
    }}><X size={16}/></button>
  </div>
}
