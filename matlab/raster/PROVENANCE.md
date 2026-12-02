# Raster backend provenance

Production helpers and workspace listeners were copied from the local
`C:\Code\raster_stim` repository at commit
`e18388c9fd65495394a21f860614f4ce04688042`
(`https://github.com/ransonlabcode/raster_stim.git`) on 2026-12-02.
Diagnostics and deprecated code were excluded. The original source was not
modified by this integration.

Integration changes add `optoRasterCommand`, custom per-frame logical masks in
`PhotoStimVolumeController` and `buildPhotoStimResonantTTL`, clip negative
electrical offsets at each active volume boundary, and end finite records at
the requested duration to within one resonant tick. The original DAQ routes,
counter ownership, resonant sample clock, completion logic and low guard are
retained. The optional MATLAB GUI is retained for reference and is not launched
by the supplied Python configuration.
