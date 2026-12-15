# PROMPTS — Raw AI prompt log (chronological)

Rules followed: every prompt sent to an AI tool is recorded verbatim in order, including
planning/help prompts and failed attempts. Entries are appended as the work proceeds.

---

### Entry 1 — Initial brief review
```
Go through this and brief me no what it is asking me to do. 
Attached file: `C:\Users\Blessy\Downloads\Q4 Power Monitor Candidate Brief.pdf`
```

### Entry 2 — Planning
```
Come up with a working plan to get all of this done.
```

### Entry 3 — File locations
```
Okay so all these files need to be built. Tell me where they'll be stored on my PC
```

### Entry 4 — Folder check
```
Is this folder created on my PC?
```

### Entry 5 — Repo connection
```
Create a folder and then can you connect it to my already existing repo?
```

### Entry 6 — Build instruction
```
This is exactly the repo i need you to connect to. Let it remain public. Keep updating the .md files as per the plan. Let commits be done regularly. Now build the necessary project as per the plan in increments.
```

### Entry 7 — Build step: initial docs + implementation
```
(Assistant proceeded to write DESIGN.md, ASSUMPTIONS.md, PROMPTS.md, then implement the
project in increments per the plan. No additional user prompt was sent for this step.)
```

---

## Notes on tool usage
- Failed attempt: the assistant's PDF reader returned "this model does not support pdf input";
  worked around by extracting text with `pypdf` (Python). No application code affected.
- Implementation was built incrementally with commits after each milestone; see `DECISIONS.md`
  for the decision log and `Where the AI was wrong and how I caught it`.
