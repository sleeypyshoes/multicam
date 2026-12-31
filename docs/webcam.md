# Webcams and USB cameras

On Windows, a Mac and a Raspberry Pi (or another Linux computer), Multicam can use the cameras of the computer it runs on: the one built into a laptop, a webcam on USB, or an HDMI
capture stick with any camera behind it. Add one with **Cameras > Add > Webcam or USB camera**. The driver is `cameras/webcam.py`.

- **Live picture**, live switching, looks, guides and phones all work as with any other camera.
- **It records on this computer**, as a webcam has no card: H.264 in a `.mov`, made with the system's own encoder, with sound. The sound is from
  the microphone that belongs to the camera, or else the computer's first one. *Sound from*, in the camera's settings, changes that. The
  microphone is only open while it records.
- The films are in `Multicam/<camera's name>` in your videos folder (`Videos` on Windows and a Pi, `Movies` on a Mac). `MULTICAM_WEBCAM_CLIPS` puts them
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

## On a Raspberry Pi

`cameras/webcam_linux.py` asks the system which cameras are on USB, and what each can do (V4L2). The Pi's own video devices, its camera socket too,
aren't listed. A camera is known by its maker's numbers and the USB socket it is in, so it is another camera in another socket.

- Sound is only from the camera's own microphone unless another is chosen, as one program at a time can have a microphone there and the PiPrompter
  has its own.
- **The PiPrompter can record a USB capture stick itself.** Only one of the two can have it: Multicam opens it only once it is added here.
- A Pi 4's chip makes the film, if a short one it is tried with comes out right. Otherwise, and on a Pi 5, the processor does (x264, its fastest), after
  the script on the same screen. A Pi that can't keep up leaves pictures out and says so in the log: choose a smaller size then.
- The user Multicam runs as must be in the groups `video` and `audio`, as the first user of Raspberry Pi OS is.
- Not tried on a real Pi yet.

`python scripts/try-webcam.py` shows and records every webcam of a computer for a few seconds and says what came of it.
