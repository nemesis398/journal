# Changelog

## 0.7.0

- `log_note.py add` takes an optional `--time HH:MM`, for a line about
  something that happened earlier. With it the line starts with that time
  instead of the time of the write; without it nothing changes. The day stays
  `--date`, else today, and the line still goes at the end of the note.
- An invalid time, anything but two ASCII digits, a colon and two ASCII digits
  from `00:00` to `23:59`, is refused with exit 2, also with `--dry-run`, and
  an unattended run still exits 3 first.
- `references/log.md` describes the option.

## 0.6.1

- The Stop hooks no longer take a mention of the writer for a run of it. They
  follow quotes, substitutions, comments and heredocs as the shell does, so a
  line in a heredoc or in a commit message does not count, and a run with a
  continued line now does.
- What another shell runs does not count either: `bash -c '...'`,
  `xargs sh -c '...'`, or a script that is written to a file first.
- The hooks read a long command in no time. One with 20 KB of blank lines
  took 15 seconds.

## 0.6.0

- A log instead of session notes: `journal.log` names a folder in the vault,
  and the skill adds one line per change to a note per day and machine there.
  Without the key it writes session notes as before, and the Values block has
  one new line that says which of the two holds.
- `log_note.py add --line TEXT` writes the line, under the lock the other
  writers hold. It refuses a line over 500 characters or with a control
  character, a note with a conflicted copy beside it, and a headless run. A
  note that is there is appended to and never replaced.
- While the log is on, `session_note.py write` refuses, the daily note and
  `journal.protectedSection` are not needed, and both Stop hooks remind of the
  log line. They count the writer, an edit under the log folder and a shell
  append (`>>`) to a file there.
- `references/log.md` tells the session what earns a line and where reports,
  decisions and lessons go.

## 0.5.0

- Antigravity support: a native manifest (`.antigravity-plugin/plugin.json`)
  and a root `hooks.json` run a Stop adapter under `agy` that reads
  Antigravity's transcript and asks once per conversation for the session
  note, after two quiet turns and only when fully idle. It stands down in a
  headless run (`agy -p`, `--print` or `--prompt` among its ancestors) and in
  a subagent.
- `session_note.py` works from agy: it takes `ANTIGRAVITY_CONVERSATION_ID` as
  the session and counts agy's interactive main conversation as attended. A
  headless agy run is refused even when it inherits Claude's variables.
- Both harnesses share their helpers in `scripts/adapter_common.py`; Claude
  Code's behavior is unchanged.

## 0.4.0

- `config.example.json` at the repository root shows the config file's
  shape with every key, and a test ties its keys to the README's key table
  and checks that it renders without a Stop line.

## 0.3.0

- `session_note.py write` takes an optional, repeatable `--project NAME`: a
  new note gets `project:` with one `"[[NAME]]"` line per hub, and a later
  call adds hubs to it. With none, there is no `project` key. The skill says
  to pick the name from the vault's `type: project` notes and never to invent
  one.
- The frontmatter follows the vault's style: lists one item per line (`domain`
  was `[a, b]`, also when a later call adds a domain), keys in the order
  `type`, `project`, `domain`, `updated`, `description`, `generated`. A key an older note lacks is added where the vault's key order
  puts it, not after `description`.

## 0.2.0

- `vault.area` places the session notes: they go to `sessions/` under it,
  `AI` by default, and `""` or `.` is the vault root. An absolute path, `..`
  or a backslash is invalid: the Values block says so, the writer refuses it
  with exit 2, and the Stop reminder stays quiet.
- `journal.dailyNote` set to `false` turns the daily note off: a session note
  gets no Day link, no daily note is read or created, and
  `journal.protectedSection` is no longer needed by the skill or the Stop
  reminder. It defaults to `true`, so a config without either key works as
  before.

## 0.1.0

- The journal skill as a plugin of its own: the session note writer, the
  daily note mechanics, and the Stop reminder as a plugin hook.
- The user's values come from `JOURNAL_CONFIG`, else
  `${XDG_CONFIG_HOME:-~/.config}/journal/config.json`, and reach the skill's
  text as a Values block when it loads.
- The prose gate runs the checker that `journal.proseCheck` names, else
  `prose-check` on the PATH; without one the gate is off and says so.
- The Stop reminder stays quiet while any key the skill stops without is
  missing, and says why in one line on stderr, once per session.
- `vault.commit` names the command that commits the session note; without it
  the note stays uncommitted. `user.name` never stops the skill.
- `journal.check` names the command that checks the vault after a write;
  without it the check is skipped and the skill says so.
- The skill grants itself its values render in `allowed-tools`, and the Stop
  hook's command ends in `|| true`, so a missing script never blocks a stop.
