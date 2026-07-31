# GenMap Hermes Profiles

This directory contains the three Hermes role distributions used by GenMap:
`dataops`, `visualops`, and `productops`.

Role instructions and public runtime configuration are versioned. Per-device
credentials, authentication, sessions, memories, databases and logs are never
part of these distributions and are not overwritten by Hermes profile update.

On a Windows computer where Hermes is installed, run:

```powershell
.\tools\Install-GenMap-HermesProfiles.ps1
```

Each profile uses `gpt-5.6-terra` through `custom:hengpura`. Configure the real
`HENGPURA_API_KEY` locally only. Image-bearing canvas calls attach the original local file natively, rather than depending on a text-only OCR fallback.

The installer also removes the eight retired GenMap role profiles:
`launchassets`, `listingops`, `productdefinition`, `marketresearch`,
`datareview`, `promotiontest`, `growthlead`, and `pm`. This keeps local Hermes
and the canvas picker aligned to the three-role model.
