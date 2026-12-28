import { useMutation, useQueryClient } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"

type BidderRate = {id:number;name:string;pay_per_bid?:string|null;pay_per_interview?:string|null;adjustment_percent?:string}

export default function PaymentRateEditor({bidder,onClose}:{bidder:BidderRate;onClose:()=>void}) {
  const client=useQueryClient()
  const save=useMutation({
    mutationFn:(body:{pay_per_bid:string;adjustment_percent:string;pay_per_interview:string|null})=>api.post(`/api/payments/bidders/${bidder.id}/rate`,body),
    onSuccess:async()=>{
      await Promise.all([client.invalidateQueries({queryKey:["payments"]}),client.invalidateQueries({queryKey:["bidder-management"]}),client.invalidateQueries({queryKey:["dashboard-metrics"]})])
      onClose()
    },
  })
  return <Card className="payment-rate-entry">
    <h2>Set payment rate for {bidder.name}</h2>
    <p>The adjustment applies to links only. Leave pay per interview empty if interviews are not paid. A new rate also updates weeks that are not recorded as paid.</p>
    <form className="payment-inline-form" onSubmit={event=>{
      event.preventDefault()
      const values=new FormData(event.currentTarget)
      save.mutate({pay_per_bid:String(values.get("pay_per_bid")),adjustment_percent:String(values.get("adjustment_percent")),pay_per_interview:String(values.get("pay_per_interview")||"")||null})
    }}>
      <label>Pay per bid (USD)<input name="pay_per_bid" type="number" min="0" max="100" step="0.000001" defaultValue={bidder.pay_per_bid??""} autoFocus={bidder.pay_per_bid==null} required disabled={save.isPending}/></label>
      <label>Adjustment (%)<input name="adjustment_percent" type="number" min="0" max="1000" step="0.0001" defaultValue={bidder.adjustment_percent??"20"} required disabled={save.isPending}/></label>
      <label>Pay per interview (USD)<input name="pay_per_interview" type="number" min="0" max="10000" step="0.01" placeholder="Not paid" defaultValue={bidder.pay_per_interview??""} autoFocus={bidder.pay_per_bid!=null} disabled={save.isPending}/></label>
      <Button disabled={save.isPending}>{save.isPending?"Saving…":"Save rate"}</Button>
      <Button type="button" variant="ghost" disabled={save.isPending} onClick={onClose}>Cancel</Button>
    </form>
    {save.error&&<p role="alert" className="inline-error">{save.error.message}</p>}
  </Card>
}
