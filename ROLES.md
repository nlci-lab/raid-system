# Roles in RAID-system (version 6)

A person's role comes from their e-mail address and from the RAID manager's
member list. Nobody is promoted by typing a number any more. The rule lives in
one file, `apps/roles.py`; the numbers are the same access levels every module
already checks (`apps/levels.py`, lower = more access).

| Signs in with | Role | Level |
|---|---|---|
| `raid_admin@nlife.in` | developer | 0.1 |
| `raid_director@nlife.in` | director | 1.1 |
| `raid_senior_manager@nlife.in` | senior manager | 1.2 |
| `raid_manager@nlife.in` | manager | 1.3 |
| any `@nlife.in` address the RAID manager added as a member | RAID member | 3 |
| any other `@nlife.in` address | NLCI staff | 4 |
| any other address | outsider | 5 |
| not signed in | anonymous | 6 |

* The manager group (director, senior manager, manager) and the developer have
  the same permissions; the manager lands on RAID Manager Dash.
* The RAID manager adds RAID members and creates / renames / deletes teams in
  **RAID Manager Dash > RAID team**, and can assign a task to any RAID member.
* A developer can pin one exception per person (e.g. an outside collaborator who
  must be treated as NLCI staff) on **Dashboard > Users & roles**; "automatic"
  removes it. Exceptions are rare and written to the audit log.
* The stored `users.level` is kept in step with the rule on every sign-in, every
  time members change, and when the app starts.
* The four mailbox addresses are listed in `ROLE_MAILBOXES` in `apps/roles.py`.
* The department Chat is for RAID members and above (level <= 3).
