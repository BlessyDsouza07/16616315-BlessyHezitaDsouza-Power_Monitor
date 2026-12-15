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

### Entry 7 — UI design refinement
```
The project has been built according to the plan but it looks a little too AI generated so get some actual design for the app that looks like it has been developed by a professional UI/UX designer.
```

### Entry 8 — Remaining work check
```
now as per the plan what is let to be done? [log this]
```

### Entry 9 — Fillable final write-up template
```
For the final write up part add a .docx file to the repo which I can fill later on. commit this. [Log it]
```

### Entry 10 — Final write-up content
```
"Read the stakeholders notes and understood the problems based on that I generated a plan then I got the AI to build it. Used Python/FlaskAPI, HTML/JS/CSS, SQLite for building it. Trade offs were that time-based splitting and held machine state are reasonable approximations for spaced readings and energy used just before a meter reset can't be recovered. Verified it by 13 tests passing. Not used Docker and notifications." Upload exactly this to the blank Write up file in the repo. remove everything that is there and only upload this. commit and log
```

---

## Notes on tool usage
- Failed attempt: the assistant's PDF reader returned "this model does not support pdf input";
  worked around by extracting text with `pypdf` (Python). No application code affected.
- Implementation was built incrementally with commits after each milestone; see `DECISIONS.md`
  for the decision log and `Where the AI was wrong and how I caught it`.
