"""weld — a small, deterministic caretaker for small Linux fleets.

One agent per machine. It senses the machine, keeps a written state,
watches the disks, and only ever touches what its policy owns.
Standard library only. No daemon: a scheduler runs it, it does its
work in one pass, and it leaves a record behind.
"""

__version__ = "1.0.0"
SCHEMA = "weld/1"
