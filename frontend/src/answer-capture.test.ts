import {expect,it,vi} from "vitest"
import script from "../confirmation/public/answers.js?raw"
import worker from "../confirmation/public/worker.js?raw"

it("captures final values and blanks without passwords, security codes or unrelated values",()=>{
  const sendMessage=vi.fn(async()=>true)
  const page=document.implementation.createHTMLDocument()
  page.body.innerHTML='<label>Email<input value="first@test.org"></label><label>Phone<input required></label><label>Verification code<input value="999999"></label><label>Why this job?<textarea>My experience</textarea></label><label>Other<input value="private"></label>'
  page.querySelectorAll("*").forEach(el=>Object.defineProperty(el,"getClientRects",{value:()=>[{}]}))
  const world:{__offerPathAnswers?:()=>unknown}={}
  new Function("chrome","document","window","globalThis",script)({runtime:{sendMessage}},page,new EventTarget(),world)
  page.querySelector("input")!.value="second@test.org"
  const result=world.__offerPathAnswers!()
  expect(result).toEqual([
    {question:"Email",kind:"contact",value:"second@test.org",required:false},
    {question:"Phone",kind:"contact",value:"",required:true},
    {question:"Why this job?",kind:"written",value:"My experience",required:false},
    {question:"Other",kind:"field",value:"Filled",required:false},
  ])
  page.body.innerHTML+='<input type="password">'
  expect(world.__offerPathAnswers!()).toEqual([])
})

it("merges steps only within the authorized job tab and current document",async()=>{
  const job={attempt:"a",path:"https://ats.test/apply",answerSite:"https://ats.test",documentId:"d",expires:Date.now()}
  const data={applicationTabs:{1:{...job,answers:[]},2:{...job,answers:[]}}}
  const listener={addListener:()=>{}}
  const session={get:async()=>data,set:async(value:object)=>Object.assign(data,value)}
  const chrome=new Proxy({storage:{session}},{get:(target,key)=>Reflect.get(target,key)??new Proxy({},{get:()=>listener})})
  const store=new Function("chrome",worker+"\nreturn storeAnswers")(chrome)
  await store(1,"d",[{question:"Email",value:"before"}])
  await store(1,"d",[{question:"Email",value:"after"},{question:"Phone",value:"123"}])
  await store(1,"stale",[{question:"Email",value:"wrong"}])
  expect(data.applicationTabs[1].answers).toEqual([{question:"Email",value:"after"},{question:"Phone",value:"123"}])
  expect(data.applicationTabs[2].answers).toEqual([])
})
