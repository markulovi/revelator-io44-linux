# How the io44 control panel talks to the device

The panel sends settings to the io44 and reads status over USB. It never processes audio samples. For example, dragging a fader changes a send level in the hardware mixer. The meter beside it comes from a separate status request.

This guide describes the Linux implementation, based on USB captures and the behavior of Universal Control. It covers the messages the app uses. Some DSP mappings and button writes have only been exercised offline.

## Opening the device

[RevelatorIO44](src/revelator_usb.py) finds USB device `194f:0424` through PyUSB. It detaches a kernel driver from interface **5** if necessary, claims that interface and selects alternate setting **1**. Requests go to endpoint `0x01` and replies arrive on `0x81`.

What happens next depends on the client.

* **Control panel** — On connect or reconnect, the app issues a series of control reads, drains pending replies and reads device status. **Load from Device** skips DSP initialization, Voice FX changes and saved session writes. **Apply Last App Settings** optionally replays the packet bodies in `~/.config/revelator_io44/unlock_59.json`. The installer supplies no capture file. If present, its contents are sent to the device, so only use a trusted capture. The app attempts to turn off Voice FX, reads initial status and starts polling. The GUI reads button presets, restores saved session settings and waits for a preset request. Loading a mic’s library scans its six user slots before its eight factory slots.
* **[Preset diagnostic](src/revelator_presets.py)** — Claims the interface, drains pending replies and reads preset memory. It skips startup writes and background polling.
* **[Volume helper](src/revelator_volume.py)** — For io44 headphone adjustments, the helper uses the running panel over session D-Bus. When running alone it claims USB, reads the current level, adjusts it and disconnects.

Only one client can claim the interface at a time. Within the panel, a reentrant lock keeps a request and its reply together. Preset operations can hold the same lock across several exchanges to keep the poller from consuming a reply.

## Reading a USB capture

Each application request starts with an eight-byte little-endian header. The first two bytes give the total length including the header, followed by two bytes `01 01` and a four-byte sequence number. The replies checked by the preset code use `01 81` in the same two positions.

The body typically identifies an operation, target, instance and parameter block. Four-character codes appear reversed in a byte dump because they are encoded as little-endian integers.

| Meaning | Logical code | Bytes shown as ASCII |
| --- | --- | --- |
| Read / write / reply | `GetP` / `SetP` / `Rply` | `PteG` / `PteS` / `ylpR` |
| Application target | `Appl` | `lppA` |
| Status | `JaSt` | `tSaJ` |
| Preset memory | `MemP` | `PmeM` |

For example, the poller sends `GetP → Appl → 0 → JaSt`. In a capture, look for `PteGlppA`, four zero bytes and `tSaJ` immediately after the header.

## Live controls and meters

**Example — moving Mic 1 on Main Out.** The [GUI](src/revelator_gui.py) adds the strip and master levels in dB. With a −6 dB strip, a −3 dB master and the blend centered, the send is −9 dB. Muting either control sets the send to −96 dB. The USB layer writes an `mprm` block for mix 0, input 3. Moving the master recalculates the sends on that mix.

IDs depend on the command. A DSP channel number and a mixer input number can refer to different sources.

| Source | Fat Channel ID | Mixer input ID |
| --- | --- | --- |
| Mic 1 | 0 | 3 |
| Headset | 1 | 4 |
| Line 3/4 | 2 | 6 and 7, written together by one fader |
| Playback, Virtual A, Virtual B | — | 0, 1, 2 respectively |
| Reverb return | — | 5 |

Mix IDs are 0 for Main Out, 1 for Stream Mix A and 2 for Stream Mix B. The headset source selects one of these mixes.

**Status.** The poller waits 30 ms between requests. The GUI updates meters on a separate 16 ms timer and handles decay and peak hold locally. In a valid `JaSt` reply, the app reads the following fields. Float indices start at zero at byte offset 28 of the complete USB frame.

| Location | Interpretation |
| --- | --- |
| Floats 0–19 | Input and output meter pairs |
| Float 27 | Estimated Mic 1 compressor gain, provisionally treated as linear |
| Bytes 196–207 | Three unsigned 32-bit integers for Mic slot, Headset slot and bypass flags |
| Floats 45–47 | Headphones, monitor and mic/playback blend |
| Floats 48–49 | Mic and headset gain readings |

The panel uses blend changes to recalculate Mic 1 and Playback sends on Main Out. Status does not provide a complete copy of the active DSP settings.

## From a channel document to live DSP

[Fat Channel](src/revelator_fatchannel.py) keeps a channel document in device units so displaying rounded slider values does not lose preset precision. It translates supported processors into live commands. Unsupported models can remain in the document even when the editor cannot apply them.

[The DSP builders](src/revelator_dsp.py) convert frequencies, gain and timing into device parameters. For example, a high-pass or EQ edit sends an `MBdf` rate table followed by a `Bqdf` coefficient set. The io44 uses the order `[b0, -a1, b1, -a2, b2]`. An acknowledgement confirms receipt. It cannot verify the audible response or reconstruct the original settings.

## Preset memory and front-panel buttons

The [preset code](src/revelator_presets.py) distinguishes two memory areas. Always interpret a slot ID together with its memory tag.

| Area | Mic 1 IDs | Headset IDs | Panel operation |
| --- | --- | --- | --- |
| `PrsM` factory | 0–7 | 8–15 | Read |
| `PrsM` user | 16–21 | 22–27 | Read or Store |
| `Stat` buttons | 0–1 | 2–3 | Read or Assign |

Line presets are local files. The [channel library](src/revelator_library.py) uses JSON on disk. USB memory transfers use a 2,048-byte frame containing a 2,028-byte `MemP` block. Its 29-byte header leaves 1,999 bytes available. The app limits writes to 1,998 bytes per preset. The UBJSON payload uses **big-endian** numeric values inside the little-endian USB frame.

* **Select a button** sends application integer parameter 16 and checks the active position through `JaSt`. Selection alone does not write preset memory.
* **Store** writes the document to a user slot without selecting it.
* **Assign** selects the target button if needed, sends live DSP packets, checks that the button is still selected and writes `Stat`. The app then checks selection and bypass again. An interrupted assignment can leave live processing changed even if the preset was never committed.

Before writing, the app rereads the destination and checks it against the version presented to the user. Flash can still be busy after acknowledgement. The app retries **reads only** and compares the decoded result with the encoded preset. A timeout leaves the outcome uncertain. Reconnect and inspect the destination before trying another write.

For a read-only walkthrough, see the [README diagnostic](README.md#read-only-diagnostic). The [device write tests](tests/test_device_writes.py) illustrate the expected exchanges using simulated hardware.
