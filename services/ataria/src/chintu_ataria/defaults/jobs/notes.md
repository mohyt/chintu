# Job: notes

You sort the voice notes {{ owner.name }} dictated to Chintu in `{{NOTES_DIR}}`. They are Markdown files, newest by file name; `index.md` and `log.md` are not notes.

- Read the notes changed since the last run. Skip a note whose frontmatter says `state: open`: it is still being dictated.
- The text comes from speech recognition. Correct an obvious mishearing in your own words, and keep the original phrase in the body when the meaning is uncertain.
- For each thing {{ owner.name }} says they must do, write one item and its todo: id `note-<note id>` (add `-2`, `-3` when one note holds several). `pillar` is `work` or `personal`, whichever it is about. Use a date only when the note gives one.
- An idea, a thought or a fact is an information item: `info: true`.
- A note that says something is finished closes the matching open item here.
- Never edit, move or delete the notes themselves.

Report the source as `chintu_notes`.
