# Spec Delta

## ADDED Requirements

### Requirement: Commits left unpushed by an earlier run are pushed after startup

When a remote is configured, the worker SHALL attempt a push in its first push
window after startup, whether or not it has made a commit since starting.
Commits that an earlier run committed but failed to push SHALL NOT wait for a
new vault change before they are retried. When no remote is configured, the
worker SHALL NOT push at startup.

#### Scenario: Backlog from an earlier run is pushed without a new edit

- **WHEN** the repository holds local commits that are not on the remote, the
  worker starts with a remote configured, and no event arrives
- **THEN** the worker pushes those commits once the queue has been quiet for the
  debounce window

#### Scenario: Nothing pending at startup

- **WHEN** the worker starts with a remote configured and the local branch is
  already on the remote
- **THEN** the startup push attempt succeeds without changing the remote

#### Scenario: Commit-only mode does not push at startup

- **WHEN** the worker starts with no remote configured
- **THEN** no push is attempted

### Requirement: Push failures are logged with git's redacted diagnostic

When a push fails, the worker's log entry SHALL include the exit code and the
last lines of git's error output, so the log alone can tell an authentication
failure from a network error or a rejected ref. Any credential embedded in a URL
in that output SHALL be redacted before it is logged, and the entry SHALL be
bounded in length.

#### Scenario: Authentication failure is named in the log

- **WHEN** a push fails because the remote rejects the credential
- **THEN** the logged failure includes the exit code and git's error text naming
  the rejection

#### Scenario: Credentials in URLs are redacted

- **WHEN** git's error output contains a URL of the form
  `scheme://user:secret@host/...`
- **THEN** the logged text shows `scheme://***@host/...` and does not contain
  the user or the secret

### Requirement: Repeated push failures are logged as a streak

Consecutive push failures SHALL be logged as one streak rather than one
identical line per attempt. The first failure after a success, or the first
since startup, SHALL log at error level. A failure whose diagnostic matches the
streak's current one SHALL log at debug level, except that the worker SHALL log
a warning-level reminder, carrying the streak's duration and attempt count, at
least once an hour while the streak lasts. A failure whose diagnostic differs
from the current one SHALL log at warning level. The first successful push after
a streak SHALL log once at info level with the streak's duration and attempt
count.

#### Scenario: Identical repeats do not flood the log

- **WHEN** three pushes in a row fail with the same diagnostic within an hour
- **THEN** exactly one entry is logged above debug level

#### Scenario: A changed error is logged again

- **WHEN** a push fails with a diagnostic different from the current streak's
- **THEN** that failure is logged at warning level with the new diagnostic

#### Scenario: A long streak keeps reminding

- **WHEN** pushes have failed with the same diagnostic for more than an hour
- **THEN** at least one warning-level reminder naming the streak's duration and
  attempt count has been logged since the streak's first entry

#### Scenario: Recovery is logged once

- **WHEN** a push succeeds after one or more failures
- **THEN** one info-level entry reports the recovery with the streak's duration
  and attempt count

### Requirement: The worker records how long pushes have been failing

The worker SHALL record, in a location outside the vault that another process in
the same container can read, whether pushes are currently failing and the wall
clock time at which the current streak of failures began. The record SHALL be
cleared only by a successful push. It SHALL survive a restart of the worker
process, so a restart does not hide a streak that is still going. When no remote
is configured, the worker SHALL remove any existing record at startup. A failure
to write the record SHALL be logged and SHALL NOT stop the worker.

The record SHALL reflect push outcomes only. Commits, sweeps and idle cycles
SHALL NOT set or clear it. A push cycle that fails to complete, because a git
command times out or because the cycle raises an unexpected error, SHALL count
as a failed push.

#### Scenario: First failed push starts a streak

- **WHEN** a push fails and no streak is recorded
- **THEN** the record shows pushes failing since the time of that failure

#### Scenario: A hung push cycle counts as a failure

- **WHEN** a git command in the push cycle times out, so no push result is
  returned
- **THEN** the failure is logged and recorded as part of the streak

#### Scenario: An unexpected error in the push cycle counts as a failure

- **WHEN** the push cycle raises an error other than a git failure or timeout,
  for example because git cannot be executed
- **THEN** the failure is logged as part of the streak, with the error's
  details on entries above debug only, and recorded

#### Scenario: Further failures keep the start time

- **WHEN** a push fails while a streak is already recorded
- **THEN** the recorded start time is unchanged

#### Scenario: A successful push clears the streak

- **WHEN** a push succeeds while a streak is recorded
- **THEN** the record shows pushes not failing

#### Scenario: Commits do not clear the streak

- **WHEN** a streak is recorded and the worker makes a commit but no push
  succeeds
- **THEN** the record still shows the original start time

#### Scenario: A restart keeps the streak

- **WHEN** the worker process restarts while a streak is recorded and a remote
  is still configured
- **THEN** the record keeps the original start time until a push succeeds

#### Scenario: Commit-only mode clears a leftover record

- **WHEN** the worker starts with no remote configured and a record from an
  earlier run exists
- **THEN** the record is removed
