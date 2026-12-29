# Review Extraction

[English version](README.en.md)

MVP pour extraire automatiquement des paramètres méthodologiques d'articles PDF dans une revue systématique, avec validation par un second agent indépendant.

**Deux modes**: pipeline API (decrit ci-dessous) ou agent Claude Code sur abonnement, sans API et sans screening (voir la section "Deux modes de fonctionnement").

Le pipeline API produit:

- un screening full paper inclusion/exclusion avant extraction;
- une lecture ciblee des passages utiles pour reduire les tokens envoyes a l'API;
- des metadonnees d'etude avec preuves et confiance;
- une extraction adaptative qui envoie seulement les blocs methodologiques pertinents a l'IA;
- un JSON de screening par article;
- un fichier Excel `summary.xlsx` avec feuilles `Summary`, `Screening`, `Extraction` et `Review required`;
- un JSON structuré par article et par question;
- un CSV synthèse pour la revue;
- une confiance finale;
- les preuves textuelles utilisées;
- un indicateur `review_required`;
- un PDF surligné lorsque les citations peuvent être retrouvées dans le document.

La phase amont applique la grille:

- population: inclure les populations humaines saines ou non saines; exclure les études animales;
- outcome: inclure cinématique/posture de l'épaule; exclure le membre supérieur sans épaule;
- study design: inclure recherche prospective primaire; exclure revues, analyses secondaires/rétrospectives et proceedings;
- langue: inclure les articles en anglais.

L'extraction détaillée est lancée seulement si le screening final est `include` sans révision humaine requise. Les articles exclus ou incertains gardent un `*.screening.json`, une ligne dans `summary.csv`, et un PDF surligné des preuves de screening si le surlignage est activé.

## Deux modes de fonctionnement

| | Pipeline API (`review-extract`) | Agent abonnement (`/extract-articles`) |
|---|---|---|
| Fournisseur | OpenAI (defaut), ou Claude via `--backend` | Claude Code, abonnement Pro/Max, **sans API** |
| Screening | oui (puis extraction si `include`) | **non**: l'inclusion a ete faite par les humains |
| Agents | extracteur + validateur independant + escalade de modele | un seul extracteur a configuration gelee (protocole) |
| Cout | tokens factures | limites de l'abonnement |
| Sortie | `<article>.json`, `summary.csv/xlsx` | **meme format** `<article>.json`, `summary.csv/xlsx`, + `binary.csv` |

Le reste de ce README decrit le pipeline API (screening, extraction adaptative, benchmark...). La section suivante decrit le mode abonnement, utilise pour la revue en cours (extraction seule, protocole "AI-assisted data extraction and validation").

## Extraction des parametres sans API (abonnement Claude)

### Principe
Le LLM est un **sous-agent Claude Code** (`.claude/agents/review-extractor.md`) qui tourne dans ton application Claude Code deja connectee a ton abonnement: aucune cle API, aucune facturation au token. Le code Python ne fait que les parties deterministes (texte du PDF, verification, export). Le modele est fixe dans l'agent (`claude-sonnet-5-5`) pour que la configuration soit gelee et archivable.

### Deroulement pour un article
1. **`prepare`** (Python, aucun appel IA): extrait le texte du PDF et ecrit, dans `agent_work/<article_id>/`:
   - `context.txt`: passages cibles pour les parametres methodologiques;
   - `metadata_context.txt`: passages cibles pour les metadonnees d'etude;
   - `pages.txt`: texte complet par page (consulte seulement si le contexte cible ne suffit pas);
   - `form.md`: la grille (53 items avec reponses permises et consignes, 21 champs de metadonnees, format de sortie);
   - `extraction.template.json`: gabarit avec tous les `item_id` et `field_id`.
2. **L'agent lit** `form.md` puis le contexte, et remplit `extraction.json`: pour chaque item une reponse parmi les identifiants permis (liste pour les items a reponses multiples), une confiance, une citation exacte avec numero de page, une courte justification et `needs_human_review`. Regles: ne jamais deviner (`unclear`, `no_method_or_reference`, `not_assessed`, `not_reported`), jamais de citation inventee. Les reponses negatives par defaut (`no`, `no_method_or_reference`, `not_assessed`, `not_applicable`, `not_reported`, `NR`) n'ont pas besoin de citation.
3. **`finalize`** (Python): refuse le fichier tant qu'un item manque, est inconnu ou en double, ou qu'une reponse n'est pas dans la liste permise (l'agent doit corriger et relancer). Il verifie que chaque citation existe mot pour mot dans le PDF: une citation introuvable est retiree et l'item est marque `review_required`. Il ecrit `<article>.json` (screening vide, `validator_status=none`) puis regenere `summary.csv`, `summary.xlsx` et `binary.csv`.

`review_required` vaut `true` si l'agent le demande ou si une reponse non par defaut n'a aucune citation verifiee. La confiance de l'agent est conservee a titre indicatif mais ne declenche pas de revue: elle s'est montree instable d'un passage a l'autre sur un meme article.

### Lancer l'extraction
1. Ouvrir Claude Code connecte a l'abonnement (app Claude Code, ou `claude` puis `/login` dans un terminal) et ouvrir la session **dans le dossier du depot** (l'agent et la commande sont charges au demarrage).
2. Placer les PDF dans un dossier, nommes comme les identifiants des etudes (ex. `cov1063.pdf`).
3. Lancer:

```text
/extract-articles pdf_input outputs_claude_agent
```

La commande saute les PDF deja traites (reprise apres une limite d'abonnement), lance un sous-agent par PDF, 3 a la fois, puis rapporte le nombre de reponses a revoir. Pour un seul article, demander a l'agent `review-extractor` avec le chemin du PDF. Les etapes Python se lancent aussi a la main:

```powershell
review-agent-io prepare ".\pdf_input\cov1063.pdf" --work agent_work
review-agent-io finalize ".\pdf_input\cov1063.pdf" --work agent_work --out outputs_claude_agent
```

### Variante en ligne de commande: `--backend claude-cli`
Le pipeline Python complet (avec screening, validateur et escalade) peut aussi utiliser l'abonnement via le CLI `claude -p` (voir "Backends Claude"). Pour la revue en cours, on utilise l'agent ci-dessus car il n'y a pas de screening et la configuration est gelee.

### Sorties
- `outputs_claude_agent/<article_id>.json`: format `ArticleResult` du pipeline (compatible `review-study-pages`, `review-model-benchmark`);
- `summary.csv` / `summary.xlsx`, feuille `Review required`;
- `binary.csv`: une ligne par article, items a choix unique en colonne categorielle, items a reponses multiples en colonnes 0/1 `item__option`.

### Limites a connaitre
- **Reproductibilite**: la temperature n'est pas reglable avec l'abonnement. Archiver l'ID complet du modele, la version de Claude Code (`claude --version`), le prompt (`.claude/agents/review-extractor.md`), la grille (`form_schema.py`) et les regles de decision.
- **Volume**: un essai sur un article a consomme environ 89 000 tokens (sous-agent, Sonnet). Pour environ 1 485 articles restants, mesurer d'abord sur 3-5 articles avant de planifier: les limites de l'abonnement peuvent imposer plusieurs jours (la reprise est automatique), ou justifier une cle API / l'API Batch pour le corpus final.
- **Pas de second modele**: pas de validateur ni d'escalade automatique; la fiabilite est mesuree par l'echantillon humain (section suivante).

## Decisions a prendre et actions a faire

### Decisions prises (regles de codage)
Guide "ISB shoulder kinematics - Data extraction guide" (consignes de reference), document "ISB data extraction examples for reviewers" et reponses de Florent, integres dans `CODING_RULES` (`review_extraction/form_schema.py`), affiche a l'extracteur avant la grille:
1. **Declaration ISB globale sans methode**: "ISB recommendations explicitly stated, but no method described" (`isb_explicit_no_method`). Un enonce general ("ISB recommendations were followed") compte comme declaration explicite pour tous les items de segments et d'articulations, a coder item par item sans inferer les details manquants.
2. **`<segment>_used`**: `yes` des qu'un systeme d'axes est construit pour le segment, pas avant (un capteur seul sur le sternum, sans axes, donne `no`).
3. **`number_shoulders`**: nombre d'epaules reellement mesurees (1 par participant si un seul cote); `NR` seulement si indeterminable.
4. **Rotation alternative (NSAR) / comparaison de methodes**: si ISB fait partie des methodes testees, coder ISB (les donnees peuvent etre exprimees selon l'ISB).
5. **Nouvelle option `i_dont_know`** (items de segments et d'articulations): contradiction non resolue (ex. texte contre figure), jamais pour une simple absence de description; `not_assessed` quand rotations ou translations ne sont pas analysees. Les categories des items a choix multiples peuvent se chevaucher.
6. **Guide d'extraction**: categories avec leur libelle exact (1-8, plus `not_assessed` pour les articulations); une erreur typographique evidente n'est pas un ecart; une modification intentionnelle est un ecart (categorie 2); les details optionnels ne sont remplis que si une alternative ou un ecart est directement decrit (categorie 2 ou 5), sinon `not_applicable`; Z-up = X antero-posterieur, Y medio-lateral, Z supero-inferieur; une sequence de rotation renommee mais equivalente (axes, signes, ordre) est alignee avec l'ISB; une relation articulaire sans rotation ni translation = `No`.
7. **Reponses multiples**: les details de construction, de rotation et de translation sont des cases a cocher (variables 0/1); l'orientation du thorax (Z-up / Other) et l'option humerale sont a choix unique. La question optionnelle de l'humerus reprend exactement les choix du formulaire (Option 1, Option 2, Other) et sa condition (ISB non suivi mais alternative decrite), sans regle ajoutee.

### Decisions en attente
1. **Regle d'aptitude d'un domaine**: le protocole ne la precise pas; implementation actuelle = toutes les variables evaluables du domaine passent kappa >= 0,80 et accord >= 90 %. Variables binaires rares = risque d'echec. Confirmer ou assouplir.
2. **IC du kappa**: bootstrap percentile (1000 reps) au lieu de Donner et Eliasziw (dichotomique seulement). Confirmer la formulation dans la methode.
3. **Taille et strates**: echantillon tire = 165/1650 (39/29/97) au lieu de 170 (40/30/100), strate `year_bin` seule. Confirmer, ou ajouter une strate (population, methode de mesure).
4. **Criteres de reglage "prespecifies"**: definir ce qui arrete l'iteration (par ex. seuils par domaine sur le jeu de reglage) avant la premiere iteration; maximum 5.
5. **Configuration a geler**: modele (`claude-sonnet-5-5` ou autre), effort de raisonnement, abonnement ou API pour le corpus final.
6. **Consensus humain**: qui est le troisieme evaluateur, procedure de calibration des deux evaluateurs.
7. **Visibilite du depot**: public; `validation_study/validation_sample.csv` publie la liste du jeu de test. Passer en prive ou retirer ce fichier si le test doit rester en aveugle.

### Actions a faire
- [x] Recuperer les 165 PDF de l'echantillon (`review-validation match`: 165/165 associes, titres verifies dans le PDF).
- [x] Envoyer les gabarits et le guide d'extraction aux deux evaluateurs.
- [x] Regles de codage integrees au prompt de l'agent (`CODING_RULES`).
- [x] Gabarits des evaluateurs regeneres avec la grille du guide et un onglet `Coding rules` (meme tirage).
- [x] Lecture des figures, affiliations des auteurs et PDF surlignes.
- [ ] Extraire les 165 articles une seule fois avec la configuration gelee (`/extract-articles pdf_validation outputs_validation`).
- [ ] Exporter `ai_extraction.xlsx` (`review-validation export`) et le comparer au consensus humain (`review-agreement`).
- [ ] Valider `validation_study/journal_classification.csv`.
- [ ] Extraire le corpus restant; les domaines non aptes restent en verification humaine.
- [ ] Optionnel: mode `--extraction-only` pour le pipeline API (aujourd'hui le screening y est toujours execute); tester `--backend anthropic` avec une vraie cle.

## Extraction de l'echantillon de validation (165 articles)

Les 165 articles de l'echantillon ont deja ete envoyes aux evaluateurs humains. Il n'y a plus d'iteration avec eux:
la configuration actuelle (modele, grille, regles du guide, prompt) est gelee et les 165 articles sont extraits une
seule fois, sur plusieurs sessions si les limites de l'abonnement l'imposent.

1. Associer les PDF aux identifiants de l'echantillon (les PDF sources ne sont ni renommes ni modifies):

```bash
review-validation match --pdf-dir "<dossier des PDF inclus>"
```

   Le titre Covidence est compare au nom du fichier (titre tronque), puis l'annee et le premier auteur departagent les
   doublons; sinon le titre est cherche dans le texte des premieres pages. Les copies vont dans `pdf_validation/<article_id>.pdf`
   (local, non versionne) et le rapport dans `validation_study/pdf_matching.csv`.

2. Extraire dans Claude Code (reprend automatiquement la ou il s'est arrete):

```text
/extract-articles pdf_validation outputs_validation
```

   ou, sans occuper une conversation, en lot depuis un terminal (Claude Code sans interface, abonnement, 3 en
   parallele, outils limites a Read/Write et aux commandes `agent_io`; journaux dans `outputs_validation/logs/`):

```bash
bash scripts/run_validation_batch.sh pdf_validation outputs_validation 3
```

3. Exporter le classeur de l'IA:

```bash
review-validation export
```

   `outputs_validation/ai_extraction.xlsx` contient:
   - `Extraction`: meme disposition que les gabarits des evaluateurs (`article_id`, `study_label`, variables), donc
     `review-agreement --a outputs_validation/ai_extraction.xlsx --b <consensus humain>.xlsx` compare directement;
   - `To review`: reponses signalees, avec citation, page et justification;
   - `Evidence`: toutes les citations (celles tirees d'une figure ont une pertinence qui commence par `Figure:`);
   - `Study metadata`: donnees bibliographiques de Covidence, classe de la revue, metadonnees et affiliations extraites.

Ce que fait l'agent en plus du texte:
- **Figures**: `prepare` detecte les pages avec une legende de figure (ou une grande image ou un dessin vectoriel) et
  les rend en PNG; les figures dont la legende evoque axes, reperes, marqueurs ou montage sont prioritaires et l'agent
  doit les ouvrir. Une preuve tiree d'une figure cite le texte imprime sur la page (legende), ce qui reste verifiable.
- **Affiliations**: affiliation du premier et du dernier auteur (departement / institution / pays), toutes les
  institutions, tous les departements et tous les pays des auteurs, lus dans le PDF (pas de service externe).
- **PDF surlignes**: `finalize` ecrit une copie `outputs_validation/highlighted/<article_id>.pdf` ou chaque citation
  est surlignee (couleur par domaine, rouge si a revoir) avec une note `item: reponse`. Le PDF source n'est pas modifie.

Classe des revues: `validation_study/journal_classification.csv` propose une classe principale (et eventuellement
secondaire) pour chacune des 377 revues du corpus: biomecanique et science du mouvement, clinique, ingenierie et
capteurs, informatique/vision/IA, ergonomie, science du sport, multidisciplinaire, autre. Proposition a valider par
l'equipe avant l'analyse par lectorat.

## Lecture ciblee pour reduire les tokens

Avant chaque appel OpenAI, le pipeline extrait le texte par page puis construit un contexte cible:

- screening: pages d'abstract/methodes et passages contenant population, outcome, study design, shoulder, human/animal, review/proceedings;
- extraction: passages contenant methodes, instrumentation, marqueurs/capteurs, segments thorax/clavicle/scapula/humerus, coordinate systems, ISB, Euler sequences, translations/rotations;
- validation: le second agent reste independant et recoit un contexte cible plus large que le premier agent.

Si le screening cible reste `uncertain` ou demande `review_required`, le pipeline relance uniquement le screening avec le contexte complet du PDF. Cela garde une securite pour les cas difficiles sans refaire une lecture complete sur les articles simples.

La console affiche le volume envoye:

```text
[1/12] article.pdf: target screening context: 18000/52000 chars (35%), pages 1, 2, 4, 5
[1/12] article.pdf: target extraction context: 29000/52000 chars (56%), pages 1, 3, 4, 5, 6
```

## Suivi tokens et couts

Chaque reponse OpenAI contient normalement un compteur `usage`. Le pipeline l'enregistre dans le JSON final de l'article et l'affiche dans la console:

```text
[1/12] article.pdf: usage screening: model=gpt-5.5, input=18432, cached_input=1024, output=912, total=19344, cost=$0.119520
[1/12] article.pdf: usage extraction: model=gpt-5.4, input=28120, cached_input=0, output=4210, total=32330, cost=$0.184300, elapsed=42.31s
[1/12] article.pdf: article usage: input=62100, cached_input=2048, output=8420, total=70520, cost=$0.587300, ai_elapsed=135.42s, processing=141.03s
```

Les exports ajoutent:

- `summary.csv`: colonnes `usage_input_tokens`, `usage_cached_input_tokens`, `usage_output_tokens`, `usage_total_tokens`, `usage_estimated_cost_usd`, `ai_elapsed_seconds`, `processing_seconds`;
- `summary.xlsx`: feuille `Usage` avec une ligne par etape (`screening`, `screening_validation`, `extraction`, `extraction_validation`) et son `elapsed_seconds`.

Les couts sont calcules automatiquement a partir du modele utilise (`gpt-5.5`, `gpt-5.4`, `gpt-5.4-mini`, etc.) avec les tarifs OpenAI Standard / Short context et les taxes. Par defaut, le taux de taxe est celui du Quebec: 14.975%.

```text
OPENAI_TAX_RATE=0.14975
```

Les variables `OPENAI_*_COST_PER_1M` existent encore comme overrides optionnels si les prix changent, mais elles peuvent rester vides.

Pour voir la table de prix utilisee par le code:

```powershell
review-pricing
```

## Backends Claude (abonnement ou API Anthropic)

`--backend` (ou `REVIEW_BACKEND` dans `.env`) choisit le fournisseur; le pipeline reste identique:

- `openai` (defaut): API OpenAI, comme avant;
- `claude-cli`: Claude Code en mode non interactif (`claude -p`), facture sur l'abonnement Pro/Max, sans cout en dollars. Prerequis: Claude Code installe et connecte (`claude`, puis `/login`); sinon definir `CLAUDE_CLI_PATH`;
- `anthropic`: API Anthropic (`pip install -e ".[anthropic]"`, `ANTHROPIC_API_KEY` dans `.env`).

```powershell
review-extract .\pdf_input --out .\outputs_claude --backend claude-cli --workers 1 --limit 3 --no-highlight
```

Modeles par defaut: `claude-sonnet-5-5` (extraction/validation) et `claude-opus-5-5` (escalade). Surcharge via `--model` etc. ou `CLAUDE_MODEL`, `CLAUDE_VALIDATOR_MODEL`, `CLAUDE_FALLBACK_MODEL`, `CLAUDE_FALLBACK_VALIDATOR_MODEL`; `CLAUDE_EFFORT` regle l'effort de raisonnement du CLI.

Notes:
- avec `claude-cli`, les tokens sont comptes mais le cout est vide (abonnement); quand la limite du plan est atteinte, relancer la meme commande reprend depuis les JSON existants;
- pour un protocole reproductible, archiver l'ID complet du modele et la version du CLI (`claude --version`); la temperature n'est pas reglable via le CLI;
- garder `--workers` bas (1-2) pour menager les limites de l'abonnement.

## Etude de validation (protocole d'extraction assistee par IA)

1. **Echantillon a priori** (avant tout travail sur le prompt): echantillon aleatoire stratifie de 10 %, scinde en developpement / reglage / test (40/30/100 mis a l'echelle), avec gabarits Excel vierges pour deux evaluateurs humains en aveugle:

```powershell
review-sample .\pdf_input --out .\validation_study --strata-cols year_bin
```

   Sorties: `validation_sample.csv`, `sample_manifest.json` (graine, tailles, hash de la population), `human_extraction_rater_A.xlsx` et `_B.xlsx` (listes deroulantes + onglet `Codebook`). Un echantillon existant n'est jamais retire de nouveau sans `--force`. `--results <dossier JSON>` permet de stratifier aussi sur les metadonnees (ex. `--strata-cols year_bin,population_type`).

   Echantillon reel de la revue (1650 etudes incluses, 165 tirees, graine 20260101, strate `year_bin`; 39 developpement / 29 reglage / 97 test): `validation_study/`. La liste allegee `included_studies.csv` (sans resumes ni notes du relecteur) redonne exactement le meme tirage:

```powershell
review-sample validation_study\included_studies.csv --out validation_study --id-col article_id --year-col "Published Year" --label-cols "Study,Title" --strata-cols year_bin --force
```

2. **Tableau large avec variables binaires** (les items a reponses multiples, "Select all", deviennent des colonnes `item__option` 0/1):

```powershell
review-binary --results .\outputs_claude_agent
```

   `binary.csv` est aussi regenere par l'agent a chaque article (`review-agent-io finalize`).

3. **Accord** (% exact + IC de Wilson, kappa de Cohen non pondere + IC 95 % bootstrap, seuils kappa >= 0,80 et accord >= 90 %, verdict par domaine):

```powershell
review-agreement --a human_consensus.xlsx --b .\outputs_claude_agent\binary.csv --sample .\validation_study\validation_sample.csv --subset tuning --out .\agreement_tuning
review-agreement --a rater_A.xlsx --b rater_B.xlsx --label human_vs_human --out .\agreement_human
review-agreement --a human_consensus.xlsx --b .\outputs_claude_agent\binary.csv --sample .\validation_study\validation_sample.csv --subset test --final-evaluation --out .\agreement_test
```

   Le sous-ensemble `test` exige `--final-evaluation` et ne peut etre evalue qu'une fois (fichier verrou). Un domaine est declare apte seulement si toutes ses variables evaluables passent les deux seuils.

## Installation

```powershell
conda env create -f environment.yml
conda activate review-extraction
copy .env.example .env
```

Ajoutez votre clé dans `.env`:

```text
OPENAI_API_KEY=sk-...
```

## Usage CLI

```powershell
review-extract .\pdfs --out .\outputs
```

Ou pour un seul PDF:

```powershell
review-extract .\paper.pdf --out .\outputs
```

Options utiles:

```powershell
review-extract .\pdfs --out .\outputs --no-highlight
review-extract .\pdfs --out .\outputs --model gpt-5.4 --validator-model gpt-5.4 --fallback-model gpt-5.5 --fallback-validator-model gpt-5.5
review-extract .\pdf_input --out .\outputs_hybrid_10 --limit 10 --workers 2 --no-highlight
```

Si un evaluateur decide qu'un article exclu par le screening doit tout de meme etre inclus, utilisez l'override humain:

```powershell
review-extract ".\pdf_input\article.pdf" --out ".\outputs_reviewer_overrides" --force --force-include
```

`--force-include` garde les details du screening dans le JSON, mais force l'extraction des metadonnees et des parametres methodologiques. Utilisez-le de preference sur un seul PDF ou sur un petit lot explicitement valide par les evaluateurs.

Pour estimer le cout et le temps de l'approche hybride sur 10 articles sans surlignage:

```powershell
review-extract .\pdf_input --out .\outputs_hybrid_10 --limit 10 --workers 2 --no-highlight
```

La fin de la console donne le total et la moyenne par article:

```text
Processed 10 PDF(s).
Estimated OpenAI cost: $3.245100 ($0.324510/article).
OpenAI elapsed time: 1324.20s (132.42s/article).
Processing time: 1390.15s (139.02s/article).
```

## Strategie hybride recommandee

Par defaut, le pipeline utilise une strategie hybride:

- screening initial: `gpt-5.4`;
- validation du screening: `gpt-5.4`;
- si le screening reste `uncertain` ou demande `review_required`: relance screening + validation avec `gpt-5.5` sur le contexte complet;
- extraction detaillee: `gpt-5.4` seulement si le screening final est clair;
- si l'extraction est divergente, insuffisamment prouvee ou demande `review_required`: relance extraction + validation avec `gpt-5.5`.

Variables `.env` correspondantes:

```text
OPENAI_MODEL=gpt-5.4
OPENAI_VALIDATOR_MODEL=gpt-5.4
OPENAI_FALLBACK_MODEL=gpt-5.5
OPENAI_FALLBACK_VALIDATOR_MODEL=gpt-5.5
```

La console indique explicitement quand une escalade vers `gpt-5.5` est declenchee.

## Metadonnees d'etude

Pour les articles inclus, l'IA extrait aussi les champs descriptifs suivants:

- Study ID, first author, year, title, journal, DOI;
- study design/purpose, country of data collection, source used to identify country;
- population type, condition studied, number of participants, number of shoulders;
- age, sex distribution, side studied;
- movement/task, active/passive movement, main plane of movement;
- ISB recommendation cited, data availability.

Chaque champ est stocke dans le JSON article avec `value`, `confidence`, `evidence` et `rationale_short`.

Les anciens JSON generes avant cette fonctionnalite n'auront pas ces champs. Pour les ajouter, relancez l'analyse des articles concernes avec `--force`, ou utilisez un nouveau dossier de sortie.

## Extraction adaptative

Avant l'extraction detaillee, le pipeline effectue une courte planification pour identifier les blocs reellement presents:

- `measurement_methods`;
- segments: `thorax`, `clavicle`, `scapula`, `humerus`;
- articulations: `thorax_global`, `clavicle_thorax`, `scapula_clavicle`, `scapula_thorax`, `humerus_scapula`, `humerus_thorax`.

Les blocs `present` ou `unclear` sont envoyes a l'extracteur et au validateur. Les blocs clairement `absent` sont remplis automatiquement avec des reponses conservatrices (`no`, `not_assessed`, `no_method_or_reference`) et restent visibles dans les exports avec `validator_status=auto_absent`.

Validation avec le fichier Word de reference `Test_paperX_XX.docx`: la grille couvre les methodes de mesure, les segments thorax/clavicule/scapula/humerus, les axes orientation/construction, l'origine SCS, les articulations, les rotations/translations et les sous-details optionnels du formulaire.

Pour accelerer plusieurs articles, utilisez:

```powershell
review-extract .\pdf_input --out .\outputs --workers 2
```

Chaque worker cree son propre agent OpenAI pour eviter de melanger les usages tokens/couts entre articles. Augmentez `--workers` progressivement si vous ne rencontrez pas de rate limits.

## Pages de lecture par etude

Une sortie post-hoc cree un classeur Excel type "page Covidence", avec un onglet par etude et une mise en page compacte pour lecture/revision:

```powershell
review-study-pages --results .\outputs_hybrid_10 --out .\study_pages
```

Pour un format plus proche du fichier Word, avec choix de reponse, screening en premier et une colonne separee pour les preuves utilisees:

```powershell
review-study-pages --results .\outputs_hybrid_10 --out .\study_pages_hybrid_10_choice --choice-format
```

Ce format contient, dans chaque onglet:

- `1. Screening`;
- `2. Study-level data`;
- `3. Word extraction form`;
- `Allowed choices / coding`;
- `Selected answer`;
- `Evidence used`;
- `Confidence`, `Review required`, `Status` et `Rationale / notes`.

Pour diviser les classeurs par premiere lettre de Study ID:

```powershell
review-study-pages --results .\outputs_hybrid_10 --out .\study_pages --split-by-letter
```

Chaque onglet combine les metadonnees, la decision de screening, les criteres, les reponses d'extraction, les statuts de validation et les items `review_required`. La page est configuree en paysage avec ajustement a une page pour faciliter l'impression ou la lecture rapide.

## Reprise sans relancer l'IA

Par defaut, la CLI reutilise les fichiers deja presents dans `outputs`:

- si `article.json` existe, aucun appel OpenAI n'est refait pour cet article;
- si seul `article.screening.json` existe, le screening est reutilise et le pipeline reprend a l'extraction detaillee si elle est autorisee;
- les PDF surlignes, `summary.csv` et `summary.xlsx` peuvent etre regeneres a partir des JSON existants.

Commande de reprise:

```powershell
review-extract .\pdf_input --out .\outputs
```

La console affiche la progression:

```text
Found 12 PDF(s) to process.
[1/12] article.pdf: reuse existing JSON: article.json
[1/12] article.pdf: done
[2/12] autre_article.pdf: extract PDF text
[2/12] autre_article.pdf: screen full paper
```

Pour forcer une nouvelle analyse OpenAI et ignorer les JSON existants:

```powershell
review-extract .\pdf_input --out .\outputs --force
```

Pour relancer un article que les evaluateurs veulent inclure malgre une exclusion IA:

```powershell
review-extract ".\pdf_input\article.pdf" --out ".\outputs_reviewer_overrides" --force --force-include
```

Cela est utile apres une revue humaine du screening. La sortie peut ensuite etre transformee en page Excel:

```powershell
review-study-pages --results ".\outputs_reviewer_overrides" --out ".\study_pages_reviewer_overrides" --choice-format
```

## Benchmark de modeles

Les JSON actuels dans `outputs` peuvent servir de reference 5.5 pour comparer des modeles candidats:

```powershell
review-model-benchmark .\pdf_input --reference-out .\outputs --out .\benchmark_outputs --models gpt-5.4 gpt-5.4-mini
```

Le benchmark choisit automatiquement les bons tarifs par modele et applique `OPENAI_TAX_RATE`.

Pour tester d'abord sur quelques articles:

```powershell
review-model-benchmark .\pdf_input --reference-out .\outputs --out .\benchmark_outputs --models gpt-5.4 gpt-5.4-mini --limit 3
```

Les resultats sont ecrits dans:

- `benchmark_outputs\benchmark_summary.csv`
- `benchmark_outputs\benchmark_articles.csv`
- `benchmark_outputs\benchmark_disagreements.csv`
- `benchmark_outputs\benchmark.xlsx`

Si les sorties candidates existent deja, elles sont reutilisees. Pour comparer sans aucun appel OpenAI:

```powershell
review-model-benchmark .\pdf_input --reference-out .\outputs --out .\benchmark_outputs --models gpt-5.4 gpt-5.4-mini --compare-only
```

## Echanges avec Covidence

Covidence est traite ici comme une source/destination de fichiers. Le flux robuste est:

1. telecharger depuis Covidence un dossier ou ZIP contenant les full texts;
2. copier les PDF dans `pdf_input`;
3. lancer `review-extract`;
4. exporter les decisions et extractions dans des CSV/XLSX lisibles pour Covidence ou pour archivage.

Importer les PDF depuis un dossier ou ZIP Covidence:

```powershell
review-covidence import-pdfs .\covidence_download --out .\pdf_input
review-covidence import-pdfs .\covidence_download.zip --out .\pdf_input
```

La commande cree aussi un manifeste:

```text
pdf_input\covidence_pdf_manifest.csv
```

Exporter les resultats vers des fichiers de transfert:

```powershell
review-covidence export-results --results .\outputs --out .\covidence_export
```

Fichiers produits:

- `covidence_export\covidence_screening_results.csv`
- `covidence_export\covidence_extraction_results.csv`
- `covidence_export\covidence_results.xlsx`

Limite actuelle: sans API Covidence officielle configuree ici, le projet ne se connecte pas directement au site Covidence. On evite donc l'automatisation fragile du navigateur/login et on passe par les exports/imports fichiers.

### Accord a partir d'un export Covidence (humain-humain et Claude-humain)

```powershell
python -m review_extraction.covidence_human --export review_722516_<date>.xlsx --claude outputs_consensus --claude outputs_test10 --claude outputs_validation --out agreement_covidence
```

L'export Covidence (une ligne par evaluateur) est converti vers les codes du formulaire. Les deux evaluateurs d'une etude changent d'une etude a l'autre: seules des statistiques independantes de leur ordre sont rapportees (`review_extraction/rater_invariant.py`): accord humain-humain, kappa de Fleiss et alpha de Krippendorff; accord IA-humain (moyenne sur les deux humains) moins accord humain-humain sur les memes etudes, IC bootstrap par etude, non-inferiorite a -5 points; alpha avec l'IA comme 3e evaluateur. Deux analyses: `full` (les champs masques par la logique de saut de Covidence sont remplis avec les regles de codage, comme pour Claude) et `conditional` (items dependants compares seulement si les deux evaluateurs repondent "yes" a la question-filtre). Sorties: `agreement_summary.xlsx` (resume, items, variables binaires, domaines, accord par evaluateur et par paire). Les resultats contiennent les noms des evaluateurs: `agreement_covidence/` n'est pas versionne.

## Tests

Les tests unitaires utilisent `unittest`, donc ils peuvent tourner sans `pytest`:

```powershell
python -B -m unittest discover -s tests -v
```

## API locale

```powershell
uvicorn review_extraction.api:app --reload
```

Puis téléverser un PDF:

```powershell
curl -X POST "http://127.0.0.1:8000/extract" -F "file=@paper.pdf" -F "output_dir=outputs"
```

## Schemas d'architecture

### Flux global

```mermaid
flowchart TD
    A["PDF full papers<br/>pdf_input ou export Covidence"] --> B["Extraction locale du texte<br/>page par page"]
    B --> C["Construction de contextes cibles<br/>screening / extraction / validation"]
    C --> D["Screening inclusion-exclusion"]
    D --> E{"Decision finale<br/>include sans review_required ?"}
    E -- "Non" --> F["Arret de l'extraction detaillee"]
    F --> G["Sorties screening<br/>JSON, CSV/XLSX, PDF surligne"]
    G --> Q{"Override humain<br/>--force-include ?"}
    Q -- "Oui" --> H
    Q -- "Non" --> R["Audit humain / Covidence"]
    E -- "Oui" --> H["Extraction methodologique"]
    H --> I["Validation independante"]
    I --> J["Reconciliation deterministe"]
    J --> K["Sorties finales<br/>article.json, summary.csv, summary.xlsx"]
    J --> L["PDF surligne<br/>preuves retrouvees"]
    J --> M["Usage tokens + couts<br/>par etape et par article"]
```

### Cooperation des agents

```mermaid
sequenceDiagram
    participant P as Pipeline
    participant A1 as Agent principal
    participant A2 as Agent validateur
    participant R as Reconciliation
    participant H as Humain

    P->>A1: Lire le contexte cible et proposer une decision/reponse
    A1-->>P: Reponse structuree + preuves + confiance
    P->>A2: Auditer la reponse avec un contexte cible elargi
    A2-->>P: Accord, correction ou insuffisance de preuve
    P->>R: Comparer reponse initiale et audit
    R-->>P: Reponse finale + confidence + review_required
    alt Divergence, preuve faible ou incertitude
        P->>H: Marquer pour revision humaine
    else Accord avec preuve solide
        P-->>P: Continuer automatiquement
    end
```

Le second agent ne sert pas a reformuler le premier: il audite la reponse, cherche les preuves manquantes et peut corriger l'item. La reconciliation reste volontairement simple et tracable: accord + preuve augmente la confiance; divergence, faible confiance ou preuve insuffisante declenche `review_required`.

### Routage hybride des modeles

```mermaid
flowchart TD
    A["Article PDF"] --> B["Screening gpt-5.4"]
    B --> C["Validation screening gpt-5.4"]
    C --> D{"Screening clair ?"}

    D -- "Non: uncertain ou review_required" --> E["Relire le screening<br/>gpt-5.5 + contexte complet"]
    E --> F["Validation screening<br/>gpt-5.5"]
    F --> G{"Decision finale include ?"}

    D -- "Oui" --> G
    G -- "Non" --> H["Stop extraction<br/>conserver screening + preuves"]
    H --> Q{"Evaluateur inclut ?<br/>--force-include"}
    Q -- "Oui" --> I
    Q -- "Non" --> R["Fin / exclusion documentee"]
    G -- "Oui" --> I["Extraction gpt-5.4"]
    I --> J["Validation extraction gpt-5.4"]
    J --> K{"Extraction fiable ?"}
    K -- "Oui" --> L["Resultat final automatique"]
    K -- "Non: divergence, preuve faible<br/>ou review_required" --> M["Extraction gpt-5.5"]
    M --> N["Validation extraction gpt-5.5"]
    N --> O["Reconciliation finale"]
    O --> P["Resultat final ou revision humaine"]
```

Cette strategie garde `gpt-5.4` comme modele de travail pour limiter les couts, puis reserve `gpt-5.5` aux articles incertains, complexes ou divergents.

### Sorties, couts et reprise

```mermaid
flowchart LR
    A["Appels OpenAI"] --> B["usage tokens<br/>input, cached input, output"]
    B --> C["Estimation cout USD<br/>prix modele + taxes"]
    C --> D["article.json"]
    C --> E["summary.csv"]
    C --> F["summary.xlsx<br/>feuille Usage"]

    D --> G{"Relance du pipeline"}
    G -- "article.json existe" --> H["Reutiliser sans appel OpenAI"]
    G -- "seul .screening.json existe" --> I["Reprendre apres screening"]
    G -- "--force" --> J["Refaire les appels OpenAI"]
    G -- "--force-include" --> K["Override humain<br/>extraire malgre exclusion"]
```

Les fichiers JSON sont la source de verite locale. Ils permettent de regenerer les exports et de reprendre une analyse sans repayer les appels deja termines.
