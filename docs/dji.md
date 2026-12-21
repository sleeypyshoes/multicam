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
