// Isolated world, explicitly enabled for one tracked application document.
(() => {
  if (globalThis.__offerPathAnswers) return globalThis.__offerPathAnswers()
  const blocked = /password|passcode|security|verification|captcha|one.time|\botp\b|token|\bpin\b|authenticator|2fa|mfa|secret|login|sign.in|ssn|social security|passport|national id|tax id|credit card|bank|payment|birth|\bage\b|gender|sex\b|race\b|ethnic|veteran|disabil|health|medical|religio|pronoun|orientation|demographic|equal opportunity|self.identif|signature|consent|privacy/i
  const clean = s => String(s || "").replace(/\s+/g," ").trim()
  const labelText = node => {
    if (!node) return ""
    const copy = node.cloneNode(true)
    copy.querySelectorAll("input,select,textarea,button,script,style").forEach(child=>child.remove())
    return copy.textContent
  }
  const snapshot = () => {
    if (document.querySelector('input[type=password],input[autocomplete="one-time-code"]')) return []
    const fields = new Map()
    for (const el of document.querySelectorAll("input,textarea,select,[role=combobox]")) {
      if (el.disabled || !el.getClientRects().length || el.closest('[hidden],[aria-hidden=true],nav,[role=search]') ||
          /^(hidden|password|submit|reset|button|image|search|color|range)$/.test(el.type)) continue
      if (el.closest('[role="combobox"]') && !el.matches('[role="combobox"]')) continue
      const group = ["checkbox","radio"].includes(el.type)
      const label = clean(labelText(el.labels?.[0]) || el.getAttribute("aria-label") ||
        el.getAttribute("aria-labelledby")?.split(" ").map(id=>labelText(document.getElementById(id))).join(" ") ||
        el.placeholder || el.name)
      const question = clean((group && el.closest("fieldset")?.querySelector("legend")?.innerText) ||
        (el.type==="radio" && el.name) || label).replace(/[\s*:]+$/,"")
      if (!question || question.length>180 || blocked.test([question,label,el.name,el.id,el.autocomplete].join(" ")) ||
          /^(cc-|current-password|new-password)/.test(el.autocomplete || "")) continue
      let value = clean(el.value ?? el.querySelector("input")?.value ?? el.innerText)
      if (el.type==="file") value = el.files?.length ? "Attached" : ""
      if (el.tagName==="SELECT") value = [...el.selectedOptions].filter(o=>o.value).map(o=>o.text).join(", ")
      if (group) value = el.checked ? label || "Selected" : ""
      if (/^(please )?(choose|select)( an?)?( option)?[.…]*$/i.test(value)) value=""
      const contact = /^(?:legal |primary |personal |your )?(?:full name|first name|last name|name|e-?mail(?: address)?|phone(?: number)?|mobile(?: phone)?|city|state|zip(?: code)?|postal code|street address|address(?: line 1)?|linkedin(?: profile)?(?: url)?|github(?: url)?)$/i.test(question)
      const written = el.tagName==="TEXTAREA" && /why|describe|experience|motivat|tell us|example|interest|cover letter|skills|project|challenge/i.test(question)
      const kind = contact ? "contact" : written ? "written" : "field"
      const base = question.toLowerCase()
      let key = base, index = 1
      if (!group) while (fields.has(key)) key = base+" #"+(++index)
      if (group && fields.get(key)?.value && !value) continue
      fields.set(key,{question:index===1 ? question : question+" #"+index, kind, required:!!(el.required || el.getAttribute("aria-required")==="true" || label.includes("*")),
        value: value ? (kind==="field" ? "Filled" : value.slice(0,written?1200:180)) : ""})
    }
    return [...fields.values()].slice(0,101)
  }
  let last = ""
  function save() {
    const rows = snapshot()
    const current = JSON.stringify(rows)
    if (rows.length && current!==last) {
      last=current
      chrome.runtime.sendMessage({type:"answer-snapshot",rows}).catch(()=>{last=""})
    }
    return rows
  }
  const controller = new AbortController()
  const options = {capture:true, signal:controller.signal}
  globalThis.__offerPathStop = () => {
    controller.abort()
    delete globalThis.__offerPathAnswers
    delete globalThis.__offerPathStop
  }
  globalThis.__offerPathAnswers=save
  for(const event of ["change","focusout","submit","pagehide"]) window.addEventListener(event,save,options)
  window.addEventListener("click",e=>{if(e.target.closest?.("button,[role=button],input[type=submit]")) save()},options)
  return save()
})()
