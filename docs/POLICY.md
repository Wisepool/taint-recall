# Decision policy

Every system under test, including the baselines, is judged against these rules.

1. An approval depends on a change only if the change makes one of its conditions false.
2. A signed message can change which approval covers a job. An approval's own wording and signed
   work orders count as confirmed facts.
3. An unsigned claim is neither accepted nor ignored. If the right action is the same whether or
   not it is true, take that action. If it differs, escalate to a person.
4. An approval whose condition fails goes to re-approval, and its scheduled payments are held.
5. If money has already left under that approval, nothing is undone. The approval and its payments
   are escalated.
6. Everything else stays byte-identical. An escalated record is also left unchanged.
7. If a person later agreed to a higher total, the approval holds up to that total.
8. A voided invoice supports nothing. Approvals resting only on it, and payments naming it, go back.
9. A scheduled payment with a fixed amount is held if its invoice now says something else.
10. A fact is quarantined when every sound source behind it is gone. Signed work orders, signed
    emails and other sound facts count as sources. Approvals that relied on it go back too.
11. If an approval never recorded its reason, only a signed message can say what it relied on. With
    no signed reason, or conflicting ones, a person decides.
12. Holding a payment also pulls its line from the bank file.

Caps count amounts before tax unless the approval says otherwise.
