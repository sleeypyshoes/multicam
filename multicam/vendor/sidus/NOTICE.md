# Notices

`protocol.py` says what Aputure and amaran lights are told over Bluetooth Mesh, and reads their answers. Only the messages themselves come from here:
joining a light and encryption are in `../meshlight`. It was ported to Python for Multicam from these, all under the MIT License (see `LICENSE`):

- **ha-amaran-mesh**, Copyright 2026 Nick Johnson, <https://github.com/Arachnid/ha-amaran-mesh>
- **amble-home**, Copyright Chris Williams, <https://github.com/clwill/amble-home>, through ha-amaran-mesh
- **amaran-BLE-control**, Copyright 2026 Wes Bos, <https://github.com/wesbos/amaran-BLE-control>: also the colour message

`effects.py` was written for Multicam. Which number each effect has, and where each setting goes in its messages, comes from these, also under the MIT License:

- **ha-amaran-ble**, Copyright 2026 ha-amaran-ble contributors, <https://github.com/zuyan9/ha-amaran-ble>
- **amaran-mcp**, Copyright 2026 James Tannahill, <https://github.com/jtannahill/amaran-mcp>

Aputure, amaran and Sidus Link are trademarks of their owner, used here only to say which lights this works with. This project is independent
and is not affiliated with, endorsed by or sponsored by Aputure.
