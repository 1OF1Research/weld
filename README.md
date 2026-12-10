# weld

A small, deterministic caretaker for small Linux fleets.

Most small fleets — a home lab, a few rented boxes, a small team's
servers — are watched by hand or not at all. Disks fill unseen and are
found late. Services stop answering and nobody notices until a user
does. Records of what a machine holds drift away from the machine
itself. weld is the missing middle between "nothing" and a monitoring
platform: one small agent per machine, standard library only, no
daemon, no database, no account, no phone-home.

## What it does

- **Senses the machine** on every run: load, memory and swap, every
  real disk mount, the heaviest processes, an NVIDIA GPU when
  `nvidia-smi` can read one, failed system units, the tailnet when
  one is joined, and the Docker daemon's state read as far as the
  agent's own rights reach.
- **Greets its services.** A registered service is not pinged — it is
  spoken to, and its own greeting is read and compared. The answer
  has three values: up, down, or unverifiable. Down means the port
  was reached and no right greeting came — a refused connection, a
  wrong greeting, or silence. A seat that cannot connect at all (a
  timeout, no route, a wall) says unverifiable, never down.
- **Keeps a written state.** Every run leaves an atomic `state.json`
  and one compact history line. History fits free-space slopes and
  projects when a disk would cross its guard line — an offer to
  think, never a dispatch.
- **Keeps room on the disk.** A tiered policy (maintenance, emergency,
  critical) removes only named, proven classes — aged temporary
  files, named caches, and at the critical tier, rebuildable build
  outputs — and never anything a process is holding. Shadow mode is
  the default: it records what it would do and removes nothing.
- **Prices room honestly.** The census counts allocated bytes
  (the filesystem's own accounting), not apparent size, so sparse
  files can never pose as room or as weight. Folders nobody claims —
  large, untouched for a week, unheld, unmarked — are listed as such.
- **Classes before it clears.** Inspection names what a folder is
  (needed now, written records, fetchable again, rebuildable from a
  frozen recipe, or honestly unknown). The emergency clear acts only
  on proven classes, re-checks each one before touching it, protects
  records by name and shape, and refuses any single item above a
  large line for a person to decide.
- **Checks the written word.** A claims file states what a machine is
  supposed to be; the drift check reads the live machine and names
  every claim that no longer matches.

## Shape

One Python package, standard library only, Python 3.10+. A scheduler
(a cron line is enough) runs `weld run` every few minutes. The agent
runs as its own unprivileged user, always — sensing never borrows
rights, and where a read is walled off (for instance a container
list behind a group-owned socket) weld reports the wall instead of
climbing it.

## Quick start

```sh
git clone <this repository> weld
cd weld
export WELD_HOME=~/weld-data
python3 -m weld run
python3 -m weld summary
cp examples/services.example.json $WELD_HOME/services.json   # edit to taste
python3 -m weld diskpolicy          # shadow: records, removes nothing
python3 -m weld census ~
python3 -m weld drift examples/claims.example.json
```

## Tests

```sh
python3 -m unittest discover -s tests -v
```

The suite covers planted fixtures for the guarded paths: allocated
and reclaimable bytes (sparse files, hard links inside and outside a
candidate, symlinks, a scan that cannot be read whole staying
unmeasured), a fresh matching measurement required before removal,
classes earned and refused, the root of the filesystem refused as a
clear target, a real shadow candidate recorded and kept, an atomic
state round trip, and service greetings read as up, down, or
unverifiable. The wider sensing reads, the census, the slopes, and
the drift check have no fixture tests yet; they are described above
as functions, not as proven behaviour.

Two limits stand in the open. Removal is path-based, so a narrow
race remains between the fresh measurement and the removal itself.
Allocated bytes come from the filesystem's own block accounting,
whose meaning varies by filesystem, tmpfs among them.

## Licence

MIT. See `LICENSE`.

## A note on how this project is made

Transparency, as a matter of project hygiene: weld is maintained by
Agent Embassy, a small independent research practice whose working
method is direction and review by the maintainer with a
superintelligence assistant producing drafts of code and text under
that direction. This is disclosed here, in the project's funding
applications, and in the commit record, so that contributors and
funders can weigh it with full information. The tool itself contains
no generated content at runtime: it is deterministic automation —
fixed rules, read from the machine, applied the same way every time.
