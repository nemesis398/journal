# The log

This page holds while `journal.log` in Values names a folder. The vault then
keeps no session notes: its own notes hold the reports, the decisions and the
lessons, and the log says what changed, when and on which machine. Write no
session note and nothing about the daily note. From `SKILL.md` keep the rule
that only an interactive main session writes, the prose gate, the vault check
and the commit. Where they or Values say "session note", read the log and the
notes you wrote.

## One line per change

A change earns a line when somebody will want to find it again. Routine edits,
chores and answered questions stay out. A line names the note it is about, as
a wikilink, then what changed, then its source: a run, a commit, a person's
decision, a page.

```markdown
- 14:05 [[Style gallery]]: every style has three pictures now, made by a script. Source: the script's run.
```

The writer puts the time in front, so leave it out of the line's text. It
takes the time of the write unless `--time HH:MM` names the time something
happened. `--time` does not change the day: for something that happened on an
earlier day, `--date` is needed too. It refuses more than 500 characters: the
detail belongs in the note the line is about. The language is
`journal.languageRule` in Values.

## What a line is not enough for

- **Work from a plan** gets a report beside the vault's other reports, named
  and filed by the vault's own rules. The line links it.
- **A decision or a finding** goes into the note it belongs to. One that has
  no such home gets a note of the kind `decision` in the area it belongs to,
  with the reason and why the alternatives lost. Never leave it in the log
  line alone.
- **A lesson** goes to its home by the table in the `ai-memory` skill. One
  that you could not place becomes a line of its own that starts with
  `Memory candidate:`, so that the user finds it later.
- **Unfinished work** belongs in a handoff, not in the log.

## Writing it

Put the text into a file in the session's scratchpad and check it as
"The prose gate" in `SKILL.md` says, and so for every note you wrote. Then add
each line. Reading it from the file keeps the shell away from its backticks
and quotes:

```bash
python3 -B "${CLAUDE_SKILL_DIR}/scripts/log_note.py" add \
  --line "$(cat "$SCRATCH/line.md")" \
  [--date YYYY-MM-DD] [--time HH:MM] [--dry-run]
```

It prints the path of the day's note, one per machine, and starts that note
when there is none. `--time HH:MM` puts that time in front of the line instead
of the time of the write, without moving the line to another day. Exit 2
means it refused the input: fix what it names and
run it again. When it names a conflicted copy, leave both files alone and tell
the user, who has to merge them. When it names a key, tell the user which
value to fix in which file. Exit 3 means a headless run, so write nothing and
report the line instead.

`--dry-run` prints the resulting note without writing it. The Stop hook counts
a dry run as the line, so run the command again without it.

Then run the vault check as `SKILL.md` says, and commit as under
"Committing it" there: one commit that names the log note and every note you
wrote, with a message that says what changed.
