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
