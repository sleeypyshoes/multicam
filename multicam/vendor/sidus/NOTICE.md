# Notices

`protocol.py` says what Aputure and amaran lights are told over Bluetooth Mesh, and reads their answers. Only the messages themselves come from here:
joining a light and encryption are in `../meshlight`. It was ported to Python for Multicam from these, all under the MIT License (see `LICENSE`):

- **ha-amaran-mesh**, Copyright 2026 Nick Johnson, <https://github.com/Arachnid/ha-amaran-mesh>
- **amble-home**, Copyright Chris Williams, <https://github.com/clwill/amble-home>, through ha-amaran-mesh
- **amaran-BLE-control**, Copyright 2026 Wes Bos, <https://github.com/wesbos/amaran-BLE-control>: also the colour message

Aputure, amaran and Sidus Link are trademarks of their owner, used here only to say which lights this works with. This project is independent
and is not affiliated with, endorsed by or sponsored by Aputure.
