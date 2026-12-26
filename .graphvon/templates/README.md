# Help a new reader get one result

Use this starter for a project’s README when the first supported action, its prerequisites or its outcome changes. Keep a working entry point. Give the reader enough to try the action and recognize success, then point to the maintained details. A list of installed files cannot answer “Did it work?”

## README starter

```markdown
# [Project name]

[Who can do what with this version, and under which conditions?]

## Try it

1. [Obtain the selected version and check its prerequisites.]
2. [Perform one useful action on a safe example.]
3. [Look for the observable result. What would a partial result mean?]

If [likely failure], [safe next step]. See [verified route to the matching
guide section] for [limits, recovery or advanced use].
```

**Example for a check viewer.** “In version 2, select a check and run its event on a sample. Look for that event and check version in the run record. If you see only **Found**, open the guide’s connection check before relying on the result.” Follow that route as a first-time reader. A link to an older guide that equates discovery with success fails the example.

## Choose only the forms the project needs

Use the project’s selected sources, paths and versions. For Graphvon version 1, look up each role in the retained setup selection (the `--profile` input and applicable defaults). With `handlers` set to `{}` and `codex` set to `false`, a generated hook profile may be absent. An omitted `templates` map uses all the starter filenames below under `.graphvon/templates/`. An explicit map selects only its entries and gives each its own project-relative path. The bundle keeps the originals in `templates/`.

For example, `templates` can map `task` to `cards/intake.md` and `guide` to `manual/howto.md`. Use those exact paths. A neighboring `manual/guide.md` is unrelated. The `skills` map selects each procedure by name and project-relative path, independently of `templates`. Forms supply inputs. The `documents` selection identifies project files and headings to check, and `message` defines checks on the actual commit message. Selecting the `readme` form alone does not designate a project README for checking.

If a role is unselected, keep an adequate local form or propose the starter for a real gap. If a selected input disappears, hold the dependent action until the owner restores it or confirms a revised choice. A project without a site can skip the site form and check its actual reader entry. Verify the provider and purpose before using a file. Add only missing information. Replace prompts with real answers, omit irrelevant parts and keep unresolved checks visible. The examples describe a fictional tool.

| Need | Role in `templates` | Starter if the project lacks an equivalent |
| --- | --- | --- |
| Help a first-time user get one result | `readme` | `README.md` |
| Start and resume local work | `task` | `task.md` |
| Explain a consequential choice | `decision` | `decision.md` |
| Teach an operation and recovery | `guide` | `guide.md` |
| Explain one change to a future maintainer | `commit` | `commit.txt` |
| Help users adopt a specific version | `release` | `release.md` |
| Publish an existing source through a site | `site` | `site.md` |
| Describe a requirement in an Issue | `issue` | `issue.md` |
| Plan the change in a Draft PR | `draft` | `draft.md` |

For a single local correction use one task entry and its check. If native records already carry the requirement and plan, continue there. Do not create a second editable copy of a rule or paste this selection table into the project README.
