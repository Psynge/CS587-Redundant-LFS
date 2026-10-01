# Instructor Scripts

These scripts are for the class instructor, not for students. They provision
the per-student repositories the assignment is turned in through, and close
them at the code deadline.

## create-student-repo.sh

Students submit a GitHub ID through its Canvas assignment. This script turns
each ID into a private repository in the class organization named
`lfs2026-<github-id>`, generated from the `lfs-assignment` template, with:

  * GitHub Actions enabled, so the test workflows run,
  * write access for the student, as an outside collaborator, and for the
    staff team, and
  * a `Student Test Check` ruleset on `main`: no direct pushes, no deletion,
    no force pushes, and a pull request with a passing `build` check before
    anything lands.

Students never join the organization, so each one sees only their own
repository. The script warns about any student who is already a member;
remove that student from the organization and they stay on as an outside
collaborator.

Instructors bypass the ruleset, so you can push a fix to a student repository
directly when you need to.

Run it over a roster file or over IDs on the command line:

```
gh auth login                                  # as an organization owner
./scripts/create-student-repo.sh --dry-run --roster roster.txt
./scripts/create-student-repo.sh --roster roster.txt
```

The roster file holds one GitHub ID per line and ignores blank lines,
`#` comments, surrounding whitespace, and a leading `@`. Re-running the
script reapplies every setting and never touches repository contents, so run
it again as late adds come in. It reports each repository it could not
finish and exits nonzero, rather than stopping at the first failure.

The token needs the permissions in [Token permissions](#token-permissions)
below. Run `--dry-run` first and read what it intends to do.

### The required check

`.github/workflows/tests.yml` reports two checks, and the ruleset requires
the cheaper one:

  * **`build`**, which only configures and compiles. This is the default
    `--status-check`. A student can satisfy it on their first commit, so it
    keeps code that does not compile off `main` without standing between
    them and every intermediate merge.
  * **`run-lfs-tests`**, which runs the whole provided suite and publishes a
    report. Requiring this would leave a student unable to merge anything
    until the entire assignment passes, so it reports rather than gates.

Pass `--status-check ''` to require no check at all, or name the other job
to gate on the full suite. Changing it means re-running the script over the
roster, which rewrites the ruleset on every existing repository.

The name is the workflow's job id, not the workflow's name or the step's.

## lock-student-repos.sh

At the code deadline, this script drops every student from write access to
read access. It prints the `main` commit it found on each repository as it
goes, which is the record of what you graded, so keep the output:

```
./scripts/lock-student-repos.sh --dry-run
./scripts/lock-student-repos.sh | tee graded-commits.txt
```

With no arguments it acts on every `lfs2026-*` repository in the
organization; name GitHub IDs to limit it to those students. It demotes the
direct
collaborators on each repository and skips staff team members, so it does
not depend on the repository name matching the student's ID.

Students keep read access and can still clone and read their work. To give
one student write access back for an extension or a regrade:

```
./scripts/lock-student-repos.sh --unlock somestudent
```

## Token permissions

Both scripts run as whoever `gh` is authenticated as, which must be an
organization owner. `gh` prefers the `GH_TOKEN` environment variable over
its stored login when both exist.

A classic personal access token needs the `repo` and `admin:org` scopes.

A fine-grained personal access token has no scopes. Create it with
**UNM-CS587** as the resource owner and **All repositories** as the
repository access, so it covers each student repository as the script
creates it, and grant:

| Permission | Level | Used for |
| --- | --- | --- |
| Repository: Administration | Read and write | generating each repository from the template, enabling Actions, adding the student, granting the staff team, writing the ruleset, and changing access at the deadline |
| Repository: Contents | Read | reading the template and the `main` commit |
| Repository: Metadata | Read | listing repositories and collaborators (always granted) |
| Organization: Administration | Read and write | creating repositories in the organization, granting a team access to one, and reading the organization's Actions policy |
| Organization: Members | Read | looking up the staff team and its members, and checking whether a student is a member |

If the organization requires approval for fine-grained tokens, an owner
approves this one under Settings > Personal access tokens before it works.

No token can read the organization's Codespaces access setting; the API
only offers a call that changes it. Check it on the Settings > Codespaces
page instead.

## One-time organization setup

The scripts assume the class organization is already set up this way:

  1. **Base permissions: None** (Settings > Member privileges), so that
     organization membership alone grants no access to student
     repositories.
  1. **A `staff` team** holding the instructor and any graders. The script
     grants it write access to each student repository and lets it bypass the
     ruleset. Pass `--staff-team ''` if you would rather not use one.
  1. **A term-specific `--prefix`.** The default is `lfs2026`. The Spring
     2025 repositories are named `lfs-implementation-<id>`, and the
     infrastructure repositories are `lfs-assignment` and `lfs-testing`, so a
     prefix of `lfs` would make the no-argument lock run act on all of them.
     Change the prefix each term rather than reusing one.
  1. **`lfs-assignment` marked as a template repository** (Settings >
     Template repository). The script generates each student repository from
     it, which gives the student a clean single-commit history to build their
     own revision history on top of.
  1. **`lfs-testing` readable by students.** The `test` submodule points at
     it over HTTPS, and `compile.sh` fails for the student if they cannot
     clone it. It is public today, which is what makes that work.
  1. **A GitHub Team plan or an Education upgrade.** Rulesets on private
     repositories need one. Without it, repository creation and access still
     work, and the script warns that `main` is unprotected.
  1. **Codespaces enabled for outside collaborators** (Settings >
     Codespaces), with a spending limit set, if students should get
     organization-billed Codespaces. Enabling them for members only leaves
     students to use their own Codespaces allowance.

## Grading

Only `main` is graded, from the state of each repository when write access
ended. To clone the whole set after locking:

```
gh repo list UNM-CS587 --limit 200 --json name --jq '.[].name | select(startswith("lfs2026-"))' |
  while read -r repo; do git clone --branch main "git@github.com:UNM-CS587/$repo.git"; done
```
