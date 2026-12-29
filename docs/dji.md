# DJI live view: when the picture breaks up

The live picture of an Osmo or Pocket comes over Wi-Fi as small packets, and each picture is built on the
one before it. One lost packet therefore smears that picture and the ones after it, until the camera
sends a picture that stands on its own:

- **Osmo Nano**: only when it is asked, and asking restarts its encoder, so at most once every 6 seconds.
- **Action 5 Pro and Pocket**: they refresh the picture a strip at a time, which takes about 1.5 seconds.

After a loss multicam keeps the last good picture on screen until the picture has healed, for 2 seconds
at most, then shows whatever there is. A short freeze in place of a smear, in other words. Packets that
only arrive out of order (up to 12 ms late) are put back in order and cost nothing.

A camera's settings (⋯) show **Picture losses**: how often it happened. Many losses mean a Wi-Fi problem
(distance, a busy channel, several cameras on one adapter) or a computer that is too busy.

## Linux: the receive buffer

Multicam asks for a 2 MB buffer for these packets. Linux gives at most `net.core.rmem_max`, often
about 208 KB, and then a busy moment can lose packets that did arrive. The log says so at the start when
the buffer is small. To raise the limit:

```
echo "net.core.rmem_max=4194304" | sudo tee /etc/sysctl.d/60-multicam.conf
sudo sysctl --system
```

then restart multicam.

## Exposure: what the camera lets this app change

- **ISO and shutter**: choosing either one puts the camera in manual, choosing AUTO for either puts both back to
  automatic. An Action 5 Pro lists its ISOs only while it is in manual, so in automatic the last list it gave for
  that mode is offered, or the usual one (100 to 25600).
- **Exposure compensation**: -3 to +3 stops in thirds, in automatic exposure only. The app sends `02/2E` and reads it
  back from `cam_expo_param`; if the camera doesn't take it, it says so. It is mapped from other Osmo cameras.
- **Metering**: no command for choosing it is known on any of these cameras, so the settings say it can't be changed here.

## The Wi-Fi password

A camera set up here has its network and password in this computer's `config.json`. The next DJI camera added on the same
network, with the password left empty, joins with that one. Pages are told which networks are remembered, never a password.

## On a hotspot of the computer's own

A Pi can make a network of its own on one Wi-Fi adapter while the other is on a Wi-Fi. **Find** and the search for a
camera look on every network the computer is on, and the hotspot is offered first in "Wi-Fi for the camera to join".
The picture needs no address typed in: the app calls the camera, which answers to where the call came from.
A 5 GHz hotspot is out of reach of a Pi Zero relay box and of an A7 III, which only have 2.4 GHz.
