---
name: tailor-application
description: Assemble a tailored CV, cover letter, and short email or form draft for a specific job posting.
---

Read `WRITING_GUIDE.md`, `profile/candidate.yaml`, `profile/components.yaml`, and the posting. Identify the role’s highest-priority needs and the candidate’s verified evidence for each.

Create an application folder under `applications/`. Save the official application URL and job description in `jd.md`, the evidence mapping in `fit.md`, and a one-page CV selection in `cv-spec.yaml`. Use `starter/demo/` for the file formats. Pick an archetype from the component bank if it fits. Override project order for the role and omit unsupported skills.

Write `cover-letter.tex` and `email.md` as requested. Use `python tools/build.py applications/<folder> --assemble` to assemble the CV, compile PDFs, run lint, and refresh the portal. Review warnings and the rendered PDFs. Add a tracker row and refresh with `python tools/sync_outputs.py`. Give the candidate the application link, upload directory, and exact filenames.
