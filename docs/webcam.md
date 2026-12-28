# Webcams and USB cameras

On Windows and on a Mac, Multicam can use the cameras of the computer it runs on: the one built into a laptop, a webcam on USB, or an HDMI
capture stick with any camera behind it. Add one with **Cameras > Add > Webcam or USB camera**. The driver is `cameras/webcam.py`.

- **Live picture**, live switching, looks, guides and phones all work as with any other camera.
- **It records on this computer**, as a webcam has no card: H.264 in a `.mov`, made with the system's own encoder, with sound. The sound is from
  the microphone that belongs to the camera, or else the computer's first one. *Sound from*, in the camera's settings, changes that. The
  microphone is only open while it records.
- The films are in `Multicam/<camera's name>` in your videos folder (`Videos` on Windows, `Movies` on a Mac). `MULTICAM_WEBCAM_CLIPS` puts them
  elsewhere.
- **Resolution and frame rate** are the camera's own. It starts at 1080p, 30 pictures a second, or the nearest it has.
- A camera's light is on while it is turned on in Multicam. **Only one program can have it**: turn it off in Multicam to use it in a video call, or
  in an interview in Studio.
- Exposure, focus and white balance stay the camera's own.

## The films

A webcam's pictures don't come evenly, and slow down in the dark. The film has a steady rate all the same, with each picture shown from the moment
it was taken, so it stays in step with the sound and with other cameras. While it is written it ends in `.part`. One that a power cut ended is
finished the next time the camera is turned on.

A finished film's time on the disk is when the recording ended, as on a camera's card. `webcams.json` in the suite's shared folder says which folder is
which camera's, for the PiPrompter:

    {"cameras": {"<folder>": {"id": "<the camera's id in Multicam>", "name": "Desk", "folder": "<folder>"}}}

## Not there

On Linux, the Raspberry Pi too, this driver isn't offered: PyAV's ready-made packages can't read cameras there. The PiPrompter records a USB
camera on a Pi itself.

`python scripts/try-webcam.py` shows and records every webcam of a computer for a few seconds and says what came of it.
