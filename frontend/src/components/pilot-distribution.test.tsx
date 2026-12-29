import {expect,it,vi} from "vitest"
import {render,fireEvent,screen} from "@testing-library/react"
import Distribution from "./pilot-distribution"

vi.mock("@/lib/api",()=>({request:async()=>({
  version:"v",today:"2026-01-01",settings:{enabled:true,"one-page":[1],complex:[]},
  recipients:[],tabs:[{id:1,title:"Search",bidder:"Example"}],
  stats:[{tab:1,category:"one-page",status:"distributed",total:8},{tab:null,category:"one-page",status:"duplicates",total:3}]
})}))

it("shows accepted totals and resets draft category changes",async()=>{
  render(<Distribution person={{email:"demo@example.org",id:1,revision:"v"}}/>)
  fireEvent.click(screen.getByText("Sheet distribution"))
  await screen.findByText("8 sent today")
  const box=screen.getByLabelText("Example Search Complex") as HTMLInputElement
  expect(box.checked).toBe(false)
  fireEvent.click(box)
  expect(box.checked).toBe(true)
  fireEvent.click(screen.getByText("Discard changes"))
  expect(box.checked).toBe(false)
})
