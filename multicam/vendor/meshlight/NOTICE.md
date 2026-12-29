# Notices

The Python files in this folder are part of **klixa-lan-devices** (`devices/mesh-light-python`), Copyright 2026 Klixa,
<https://github.com/poncho-dlv/klixa-lan-devices>, under the Apache License 2.0 (see `LICENSE`). The words of its own NOTICE file:

> Klixa Companion
> Copyright 2026 Klixa
>
> Klixa and the Klixa logo are trademarks of their respective owner. The Apache License 2.0 does not grant permission to use
> these trademarks except to describe the origin of the software.

## Changed here

- Only the parts that talk to a light were taken: not Klixa's own connection, settings, commands or tests.
- `lq_protocol.py`: `decode_status` and `decode_version` also read the answers that newer lights give (marked in the file).
- `mesh_client.py`: a light's answer is written to the detailed log, and a wait that ends says what did arrive (marked in the file).
  Sending and reading a payload is apart from the "Lq" commands, for lights with commands of their own (marked in the file).
  Looking for lights also tells one we have keys for that says it is free, as it was reset (marked in the file).
- `__init__.py` is ours.

Its comments and log messages are in French, as its authors wrote them. `multicam/lights.py` turns what can go wrong into plain English.

## Prior work

- **Lumen** by Will Moore, <https://github.com/moorew/lumen>: reports from a real SmallRig RC 120B, which are the shape of its status answer
  and the pause it needs after being switched on. No code from it is included here.

SmallRig and SmallGoGo are trademarks of their owner, used here only to say which lights this works with. This project is independent and is not
affiliated with, endorsed by or sponsored by SmallRig.

It needs the packages [bleak](https://github.com/hbldh/bleak) (MIT) and [cryptography](https://github.com/pyca/cryptography) (Apache-2.0 or
BSD-3-Clause), which are not in this folder.
