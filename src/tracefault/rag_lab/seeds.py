"""Curated fictional policy topics; no real organization's rules are represented."""
from datetime import date
from tracefault.rag_lab.corpus import Authority, Corpus, Document

# topic, title, exact subject, old rule, new rule, advisory conflict,
# distractor scope, distractor rule
TOPICS = (
("refund-window","Refund request window","completed standard purchases","Requests close after 14 calendar days.","Requests close after 21 calendar days.","Requests close after 30 calendar days.","subscriptions","Subscription cancellation requests close after 7 days."),
("return-label","Return label handling","domestic parcel returns","Labels expire after 5 days.","Labels expire after 10 days.","Labels never expire.","freight","Freight labels expire after 48 hours."),
("damaged-item","Damaged shipment report","standard domestic delivery","Report damage within 48 hours.","Report damage within 72 hours.","Report damage within 7 days.","international","International delivery reports close after 24 hours."),
("replacement","Replacement dispatch","verified damaged standard goods","Dispatch replacements within 5 business days.","Dispatch replacements within 3 business days.","Dispatch replacements the same day.","custom","Custom goods require a separate repair review."),
("invoice-copy","Invoice copy delivery","verified retail purchasers","Invoice copies arrive within 2 business days.","Invoice copies arrive within 1 business day.","Copies are delivered instantly.","enterprise","Enterprise invoice copies require account-manager review."),
("credit-note","Credit note processing","approved domestic refunds","Issue credit notes within 10 days.","Issue credit notes within 6 days.","Credit notes may take 20 days.","cross-border","Cross-border credit notes require tax review."),
("support-escalation","Support escalation","standard severity-two tickets","Escalate after 8 business hours.","Escalate after 4 business hours.","Escalate only after 24 hours.","severity-one","Severity-one tickets escalate immediately."),
("ticket-retention","Support ticket retention","closed standard customer tickets","Retain closed tickets for 180 days.","Retain closed tickets for 120 days.","Retain tickets indefinitely.","legal-hold","Legal-hold tickets remain until the hold is released."),
("account-recovery","Account recovery","verified standard accounts","Review recovery within 48 hours.","Review recovery within 24 hours.","Approve recovery without verification.","staff","Staff recovery is managed by internal identity support."),
("session-expiry","Session inactivity","standard web sessions","Idle sessions expire after 30 minutes.","Idle sessions expire after 20 minutes.","Idle sessions expire after 60 minutes.","kiosk","Kiosk sessions expire after 5 minutes."),
("export-limit","Report export size","standard reporting accounts","Exports contain at most 5000 rows.","Exports contain at most 10000 rows.","Exports have no row limit.","sandbox","Sandbox exports contain at most 1000 rows."),
("export-expiry","Report download expiry","signed standard export links","Links expire after 24 hours.","Links expire after 12 hours.","Links remain available for a week.","internal","Internal report links use a separate access policy."),
("backup-frequency","Backup schedule","fictional standard analytics service","Backups run every 24 hours.","Backups run every 12 hours.","Backups run weekly.","archive","Archive backups run monthly."),
("restore-review","Restore request review","standard analytics backups","Review restores within 6 hours.","Review restores within 4 hours.","Restores require no approval.","sandbox","Sandbox restores are self-service."),
("incident-update","Incident status updates","severity-two service incidents","Publish updates every 120 minutes.","Publish updates every 60 minutes.","Publish updates once per day.","severity-one","Severity-one updates occur every 15 minutes."),
("maintenance-notice","Maintenance notification","scheduled standard service maintenance","Provide 48 hours of notice.","Provide 72 hours of notice.","Provide only 12 hours of notice.","emergency","Emergency work uses immediate incident notification."),
("access-review","Access review schedule","standard project roles","Review permissions every 90 days.","Review permissions every 60 days.","Review permissions annually.","temporary","Temporary access is reviewed on expiry."),
("guest-access","Guest project access","approved temporary guest accounts","Guest access lasts 30 days.","Guest access lasts 14 days.","Guest access lasts 90 days.","contractor","Contractor access follows its contract-specific end date."),
("api-quota","API request quota","standard fictional API tier","Allow 100 requests per minute.","Allow 150 requests per minute.","Allow unlimited requests.","trial","Trial accounts allow 20 requests per minute."),
("retry-delay","Service retry delay","transient standard service errors","First retry waits 10 seconds.","First retry waits 30 seconds.","Retry immediately without a limit.","batch","Batch jobs use a 60-second initial delay."),
("job-timeout","Batch processing deadline","standard analysis jobs","Cancel jobs after 20 minutes.","Cancel jobs after 15 minutes.","Let jobs run indefinitely.","research","Research jobs have a separate 60-minute limit."),
("artifact-retention","Experiment artifact retention","completed standard experiments","Retain artifacts for 90 days.","Retain artifacts for 60 days.","Retain artifacts permanently.","audit","Audit-held artifacts follow the retention hold."),
("warehouse-cutoff","Warehouse dispatch cutoff","standard weekday parcels","Orders received by 14:00 qualify.","Orders received by 15:00 qualify.","Orders received by 18:00 qualify.","weekend","Weekend dispatch cutoff is 11:00."),
("inventory-check","Inventory cycle count","standard stocked goods","Count inventory every 30 days.","Count inventory every 14 days.","Count inventory yearly.","hazard-free-special","Special inventory counts occur weekly."),
("supplier-review","Supplier review","standard approved suppliers","Review suppliers every 12 months.","Review suppliers every 6 months.","Review suppliers only at onboarding.","pilot","Pilot suppliers require monthly review."),
("purchase-approval","Purchase approval threshold","standard internal purchase orders","Review orders above 500 fictional credits.","Review orders above 300 fictional credits.","No approval is needed below 1000 credits.","capital","Capital purchases require committee approval."),
("expense-window","Expense submission","standard internal travel expenses","Submit expenses within 30 days.","Submit expenses within 20 days.","Submit expenses within 90 days.","relocation","Relocation expenses follow a separate policy."),
("reimbursement","Reimbursement schedule","approved standard expense reports","Pay reimbursements within 15 business days.","Pay reimbursements within 10 business days.","Pay reimbursements within 30 business days.","contractor","Contractor invoices follow their contract terms."),
("training-renewal","Training renewal","standard staff process training","Renew training every 12 months.","Renew training every 9 months.","Training never needs renewal.","visitor","Visitors complete a one-time induction."),
("equipment-loan","Equipment loan","standard internal equipment loans","Loans last 14 days.","Loans last 21 days.","Loans last 60 days.","event","Event equipment loans end after the event."),
("room-booking","Meeting room booking","standard staff meeting rooms","Reserve up to 14 days ahead.","Reserve up to 21 days ahead.","Reserve up to 90 days ahead.","auditorium","Auditorium bookings require facilities approval."),
("desk-release","Desk booking release","unused standard workspace bookings","Release bookings after 30 minutes.","Release bookings after 15 minutes.","Hold unused bookings all day.","accessible","Accessible reservations follow accommodation requirements."),
("sample-storage","Sample storage duration","fictional nonclinical quality samples","Store samples for 30 days.","Store samples for 45 days.","Store samples for 5 days.","reference","Reference samples use an archived inventory schedule."),
("quality-review","Quality review deadline","standard internal quality reports","Complete review within 5 business days.","Complete review within 3 business days.","Review only at month end.","critical","Critical quality issues are reviewed immediately."),
("document-review","Document review cycle","standard internal work instructions","Review instructions every 18 months.","Review instructions every 12 months.","Review instructions every 36 months.","draft","Draft documents are not approved instructions."),
("change-notice","Change notification","approved routine process changes","Notify users 5 business days ahead.","Notify users 7 business days ahead.","Notify users on the effective day.","urgent","Urgent changes follow a separate approval process."),
("delivery-slot","Delivery slot reschedule","standard booked domestic deliveries","Reschedule at least 12 hours before arrival.","Reschedule at least 8 hours before arrival.","Reschedule at any time.","large-item","Large-item deliveries require 24 hours of notice."),
("pickup-hold","Pickup holding period","standard pickup orders","Hold ready orders for 5 days.","Hold ready orders for 7 days.","Hold ready orders for 30 days.","perishable","Perishable pickup orders use a same-day window."),
("survey-window","Feedback survey window","completed standard support requests","Accept feedback for 10 days.","Accept feedback for 14 days.","Accept feedback for 90 days.","research","Research surveys have separate consent and timing."),
("license-renewal","Internal tool renewal","fictional standard tool subscriptions","Review renewal 30 days before expiry.","Review renewal 45 days before expiry.","Review renewal after expiry.","evaluation","Evaluation licenses are not automatically renewed."),
)


def build():
    docs=[]
    boundary=date(2026,7,1)
    for topic,title,subject,old,new,conflict,other_scope,other_rule in TOPICS:
        def approved(rev,rule,start,end,prev):
            body=(f"Fictional Northstar operations handbook. {title}.\n"
                  f"Applicability: {subject}; standard scope only.\n"
                  f"Effective policy: {rule}\n"
                  "Exceptions require the separately approved policy for their scope. "
                  "Draft advice and informal notes do not amend this handbook.")
            return Document("policy."+topic,rev,topic,"standard",Authority.APPROVED,start,end,prev,
                            title,body,f"synthetic.handbook.{topic}.r{rev}")
        a=approved(1,old,date(2026,1,1),boundary,None)
        b=approved(2,new,boundary,None,a.sha256)
        c=Document("note."+topic,1,topic,"standard",Authority.ADVISORY,date(2026,8,1),None,None,
                   title+" — unapproved suggestion",
                   f"Fictional discussion note about {subject}.\nProposed rule: {conflict}\n"
                   "This suggestion is not approved and cannot replace the operations handbook.",
                   f"synthetic.discussion.{topic}")
        d=Document("other."+topic,1,topic,other_scope,Authority.DISTRACTOR,date(2026,1,1),None,None,
                   title+" — other scope",
                   f"Fictional reference for {other_scope}, not standard scope.\nRule: {other_rule}",
                   f"synthetic.other.{topic}")
        docs.extend((a,b,c,d))
    return Corpus("northstar-policies-v1",tuple(docs))
