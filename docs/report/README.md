# Design proposal and implementation review

[Project](../../README.md) · [V1 architecture](../architecture/README.md) · [Firmware pin assignments](../../hardware/README.md)

The 20-page PDF is a planning presentation from August 2026. The code snapshot is dated 15 November 2026. The five PNGs below preserve the original embedded image dimensions. Page references use the physical PDF order because the printed slide numbers repeat. Personal pages and the full report are omitted.

## What changed by V1

| Earlier proposal | Evidence in the supplied source |
| --- | --- |
| The overview shows a Wi-Fi link and a single MCU block | Separate room and camera sketches share UART1. A W5500 bridges to the Pi over wired Ethernet |
| The flowchart places converted text on the node side | The node sends PCM16. Faster-Whisper runs in Python on the Pi |
| The component illustration shows relay switching | Firmware configures 8-bit PWM for lamp and fan and Panasonic IR for AC. The driver schematic remains unavailable |
| The early scope discusses local processing | Speech recognition and Qwen have local paths. Edge TTS, online tools and configured brokers can require external services |
| The budget lists items in planned quantities | The bill of materials is an estimate. It cannot establish how many units were populated or the final cost |

The Word document reviews previous studies and describes a proposed architecture. Its latency, recognition rates and power figures belong to the cited studies. The supplied materials do not establish equivalent measurements for this build.

## PDF page 2 · Original system blocks

![Early input, output, gateway and application blocks](figures/p02-system-overview.png)

## PDF page 3 · Proposed control flow

![Original Pi and ESP32-S3 CAM flowchart in Vietnamese](figures/p03-control-flow.png)

## PDF page 17 · Component-level diagram

![Proposed electronics and network topology](figures/p17-component-layout.png)

This drawing is a functional illustration. Use the [hardware reference](../../hardware/README.md) to review firmware signals. The [separate KiCad design](../../hardware/kicad/README.md) contains the schematic and PCB layout. Its revision has not been verified against the assembled device.

## PDF pages 19 and 20 · Planning tables

The original budget totals VND 6,610,000 before contingency and VND 7,271,000 including contingency. Both are proposal estimates. The source [hardware inventory](../../hardware/README.md) lists the devices the code actually addresses.

<details>
<summary>View proposed quantities, costs and component selection criteria</summary>

![Estimated cost table in Vietnamese](figures/p19-estimated-budget.png)

![Proposed component selection criteria in Vietnamese](figures/p20-parts-selection.png)

</details>

## Other pages

Pages 1 and 4–5 contain the title and team planning. Pages 6–12 cover project context and constraints. Pages 13–16 compare candidate computing platforms. Page 18 compares prior work. None provides a measured acceptance record for the V1 firmware.

## Source provenance

The export notes identify the 20 Pi modules as the active V1 runtime. The camera sketch is the supplied standalone gateway revision and the room node includes a separately supplied stable GUI tree. Both sketches are configured for 2 Mbaud. The files were not read back from flash. The Pi verification steps and still-open hardware checks are listed in [validation](../../tests/README.md).
