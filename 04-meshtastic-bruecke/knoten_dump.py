import json, time
import meshtastic.serial_interface as si
iface = si.SerialInterface(devPath="COM6")
eigen = (iface.getMyNodeInfo().get("user") or {}).get("id")
print("Dieses Board:", eigen, "\n")
for schluessel, n in iface.nodes.items():
    print("=" * 60)
    print("Knoten:", schluessel, "(selbst)" if (n.get("user") or {}).get("id") == eigen else "(FREMD)")
    print(json.dumps(n, indent=1, default=str))
iface.close()
