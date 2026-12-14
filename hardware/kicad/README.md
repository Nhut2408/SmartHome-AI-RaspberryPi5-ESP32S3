# DAKTNC · KiCad hardware design

[Project overview](../../README.md) · [Firmware GPIO assignments](../README.md) · [Bench plan](../../tests/README.md)

This snapshot captures the hardware design for the smart home prototype. Open [DAKTNC.kicad_pro](DAKTNC.kicad_pro) in KiCad 10 with its standard libraries installed. Keep the project and its library tables together. Use the native files as the reference for electrical and mechanical review.

| Design file | What to inspect |
| --- | --- |
| [Schematic](DAKTNC.kicad_sch) | ESP32-S3 module and camera headers, Ethernet, sensors, audio, display, power and control connections |
| [Board layout](DAKTNC.kicad_pcb) | Rectangular outline of approximately 142.05 × 108.03 mm, 21 footprints, 154 pads and 229 track segments on B.Cu |
| [Component inventory](design-inventory.csv) | All 33 non-power schematic references compared with the PCB. This is an engineering cross-check, not a purchasing BOM |
| [Pad map](pad-map.csv) | Board pad numbers, pin functions, assigned nets and pad center coordinates in millimeters |
| [Local symbols](symbols/) and [footprints](footprints/) | Project-specific libraries resolved relative to the project folder |
| [INMP441 reference](references/INMP441/) | Standalone sensor symbol, footprint and STEP model. The PCB uses headers J3 and J4 for this module |

## Schematic overview

[![Schematic overview from the KiCad source](../../images/schematic-overview.png)](../../images/schematic-overview.png)

## Board routing

[![B.Cu routing and pad locations in top view](../../images/pcb-routing.png)](../../images/pcb-routing.png)

The previews were drawn from the KiCad source coordinates. The schematic simplifies labels, pin graphics and symbols. The routing view shows the board outline, tracks and pad positions without silkscreen or a solder mask. Neither image is manufacturing artwork.

## Hardware and firmware cross-check

| Circuit | Board evidence | Firmware or inspection point |
| --- | --- | --- |
| Microphone | U1 pins 4, 5 and 6 carry WS0, SCK0 and SD0 | INMP441 WS, BCLK and data on GPIO4, GPIO5 and GPIO6 |
| Speaker | U1 pins 7, 8 and 9 carry DIN1, BCLK1 and LRC1 to U2 | MAX98357A on GPIO7, GPIO15 and GPIO16 |
| Presence and environment | RD-04 OUT and U4 DHT11 data map to GPIO14 and GPIO8 | The sketch reads the radar as a digital presence signal |
| Lamp and fan | GPIO18 routes to PWM4 on U6 and GPIO21 to PWM5 on U7 | Independent 5 kHz, 8-bit PWM channels |
| Ethernet | U8 connects to camera headers J1 and J2. CS is named /GPI01 in the board file | Check J1 pad 3 to U8 pad 5 against camera GPIO1. Confirm the header orientation |
| Inter-board UART | U1 GPIO43 and J1 pad 1 share /TX. U1 GPIO44 and J1 pad 2 share /RX | Both sketches transmit on 43 and receive on 44. Verify that the installed camera module crosses TX to RX before relying on this layout |
| Display | U3 uses a CR2013-MI2120 symbol with an ILI9341 label | The sketch initializes an ST7789. Check the panel marking and pin order on the prototype |

## Revision notes

- The root DAKTNC project is preserved separately from older recovery snapshots. No trace, pad, net or schematic connection was changed.
- C1–C5, R1–R5, IR1 and SW1 have no matching board references. Check off-board placement, jumpers and assembly changes before synchronizing the PCB with the schematic.
- The supplied Buck and ESP32-S3 library footprints differ from the instances on the PCB. Keep the placed footprints intact until the pad dimensions and origins have been reviewed.
- The included local library tables use project-relative paths. Five machine-local references to missing 3D models were removed from the board copy. The available INMP441 model is a separate reference. The full 3D assembly is incomplete.
- The earlier Gerber outline differs from this PCB and the supplied plots lack drill data. They are excluded. Before manufacturing, reconcile the revisions, run ERC and DRC in KiCad, check the physical pinout and regenerate all plots and drill files from the same approved design.

This package has been checked structurally. It has not passed a native KiCad ERC, DRC or fabrication review.
