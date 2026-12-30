import {it,expect,vi,afterEach} from "vitest"
import {act,render,screen,cleanup,fireEvent} from "@testing-library/react"
import {ExtensionNotice} from "./extension-notice"
import {newerExtension} from "../lib/extension-version"
import {version} from "../../package.json"

afterEach(()=>{cleanup();vi.useRealTimers();vi.unstubAllGlobals();sessionStorage.clear();localStorage.clear()})
it("compares Chrome versions numerically",()=>{
  expect(newerExtension("5.10.0","5.9.9")).toBe(true)
  expect(newerExtension("5.10.0","5.10.0.0")).toBe(false)
  expect(newerExtension("5.10.0","6.0.0")).toBe(false)
  expect(newerExtension("5.10.0","unknown")).toBe(false)
})
it("alerts on a connected older version and clears when reconnected",()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>new Response()))
  render(<ExtensionNotice/>)
  const report=(v:string)=>act(()=>{window.dispatchEvent(new MessageEvent("message",{origin:location.origin,source:window,data:{type:"offerpath:extension-version",version:v}}))})
  report("5.7.0")
  expect(screen.getByRole("link").getAttribute("href")).toBe("/downloads/offerpath-confirmation-chrome.zip")
  report(version)
  expect(screen.queryByRole("link")).toBeNull()
})
it("allows dismissing the release notice for an unknown version",()=>{
  vi.useFakeTimers()
  vi.stubGlobal("fetch",vi.fn(async()=>new Response()))
  render(<ExtensionNotice/>)
  act(()=>vi.advanceTimersByTime(2600))
  expect(screen.getByText(/Connect the extension/)).toBeTruthy()
  fireEvent.click(screen.getByRole("button",{name:"Dismiss extension notice"}))
  expect(screen.queryByRole("link")).toBeNull()
})
