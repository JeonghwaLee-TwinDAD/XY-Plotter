# Reference documents: 3-way lap test for flow grind

Downloaded 2026-12-04 for the review of the 3-way lap test.

| File | What it is | Source |
|---|---|---|
| `US5333112_Automatic_flow_grind_system_and_method.pdf` | US patent 5,333,112, *Automatic flow grind system and method*. Defines lap from the X-axis intercepts of per-land flow-vs-position fits (positive-side intercept minus negative-side intercept), the 10–25 % / 5–15 % fit bands, null leakage, and 3-way vs. 4-way land pairing. Official USPTO copy, 27 scanned pages (no text layer). | https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/5333112 |
| `US4066099_Zero_lap_valve.pdf` | US patent 4,066,099, *Zero lap valve*. Background on matching spool lands to sleeve ports to minimize lap. Official USPTO copy, 8 scanned pages (no text layer). | https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/4066099 |
| `PowerMotion_Expansion_of_the_null_zone.html` | Power & Motion article, *Expansion of the null zone*: overlap vs. underlap, lap sign convention, gain at null. Saved web page; images and styling load from the web. | https://www.powermotiontech.com/hydraulic-valves/expansion-null-zone |
| `HydraulicsPneumatics_Asymmetrical_overlap.html` | Hydraulics & Pneumatics article, *Asymmetrical overlap*: unequal lap on the metering edges and the resulting null shift. Saved web page; images and styling load from the web. | https://www.hydraulicspneumatics.com/hydraulic-valves/asymmetrical-overlap |

## Moved from the former `Archieve/` folder

| File | What it is |
|---|---|
| `HR70600008-Rev- FG Validation Report.pdf` | Woodward HRT flow-grind validation report: new DAQ system vs. X&Y recorder; lap, pressure-gain and leakage specs; Appendix A has the recorder and DAQ test plots. |
| `Servo Validation Report -HR70300070-RevB.pdf` | Servo validation report HR70300070, Rev B. |
| `Moog_tb117[1].pdf` | Moog technical bulletin 117. |
| `TPI_FG.py`, `XYPlotter.py` | The original flow-grind test program and plotter that the current app was refactored from (reference only; not used by the app). |

## Not downloaded

- **SAE ARP490G, *Electrohydraulic Servovalves*** (defines servovalve terms, including lap). Paid standard: https://saemobilus.sae.org/standards/arp490g-electrohydraulic-servovalves

## Searchable text of the patents

The PDFs above are page scans. Searchable text is on Google Patents:

- US5333112: https://patents.google.com/patent/US5333112
- US4066099: https://patents.google.com/patent/US4066099A/en
