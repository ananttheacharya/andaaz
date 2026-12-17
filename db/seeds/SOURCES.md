# Andaaz Culinary Knowledge Base — Data Provenance & References

All YAML files in `db/seeds/` (`units.yaml`, `ingredients.yaml`, `utensils.yaml`, `techniques.yaml`, `dishes.yaml`) are **first-party curated domain ontologies** authored specifically for the Andaaz culinary capture, metrology, scaling, and verification pipeline.

**No copyrighted cookbooks, proprietary databases, or third-party recipe websites were scraped.**

## Reference Sources & Physical Calibration

1. **Ingredient Bulk Densities (`density_g_per_ml`, `form_densities`) & Piece Weights (`typical_piece_g`)**
   - *Indian Food Composition Tables (IFCT 2017)* — ICAR–National Institute of Nutrition (NIN), Hyderabad (edible-portion weights and regional food taxonomy across Hindi, Kannada, Marathi, Tamil, Telugu, Bengali, Gujarati, Punjabi, and Malayalam).
   - *FAO / INFOODS Density Database (Version 2.0)* — Food and Agriculture Organization of the United Nations (bulk density ranges in g/ml for dry grains, pulses, flours, grated/chopped vegetables, dairy, fats, and syrups).
   - *USDA FoodData Central (Foundation & SR Legacy)* — cross-checks for standard metric cup/tablespoon mass equivalents of global baking, pasta, dairy, nut, and spice staples.

2. **Granular & Cut Dimensions (`typical_grain_mm`)**
   - Standard physical agronomy & sieve-grade ranges for aged vs raw rice cultivars (`basmati_rice` ~7.2 mm, `sona_masoori` ~5.0 mm, `gobindobhog_rice` ~4.0 mm), split vs whole pulses, whole Indian tempering spices (`rai`, `jeera`, `saunf`, `methi`, `ajwain`, `kalonji`, `khus khus`), semolina grades (`rava_fine` / chiroti vs `rava_coarse` / bansi), and flours. Used by W7 geometry (`andaaz_metrology`) to determine Nyquist resolvability (`nyquist_min_mm`).

3. **Household Units (`units.yaml`) & Utensil Priors (`utensils.yaml`)**
   - Empirical water-displacement and caliper measurements across standard Indian stainless-steel ware (katoris 100/150/220 ml, household chai cups 150 ml, cutting glasses 90 ml, steel tumblers 250 ml, masala dabba 20 cm outer tin with seven 7.0 cm / 60 ml inner katoris and 2 ml masala spoons, rotis chakla 25 cm, kadhai, patila, tadka pan, appachatti, paniyaram pan, pressure cookers 2 L / 3 L / 5 L).
   - Standard Indian domestic LPG brass burner head diameters (`gas_burner_small` ~6.5 cm, `gas_burner_medium` ~8.0 cm, `gas_burner_large` ~10.0 cm) used as fixed-size visual metric scale anchors.
   - Traditional Indian market & heirloom weights (`pao` = 250 g, `adh_pao` = 125 g, `chhatank` ≈ 58.3 g, `tola` ≈ 11.66 g, `ser` ≈ 1000 g household convention).

4. **Dish Taxonomy & Bayesian Culinary Priors (`dishes.yaml`)**
   - `typical_ratios` express broad `[lo, hi]` physical envelopes (e.g., hydration ratios for chapati vs poori vs rava upma vs khichdi, 1:1:1:3 gurudwara/sheera halwa canon, 4:1 idli rice-to-urad ratio, milk-to-carrot reduction envelopes for gajar ka halwa) used solely as weak Bayesian priors when resolving ambiguous `"andaaz se"` quantities. Calibrated family measurements and visual/speech witnesses always take precedence through inverse-variance fusion.

5. **Multilingual Synonyms (`en`, `hi`, `kn`, `mr`, `ta`, `te`, `bn`, `gu`, `pa`, `ml`)**
   - Curated everyday spoken kitchen vocabulary in both native Unicode scripts and common Romanized/Hinglish/Kanglish transcriptions to support ASR keyterm priming and fuzzy phonetic lookup.
