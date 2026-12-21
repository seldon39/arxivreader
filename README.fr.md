# arXivReader

[English](README.md) · **Français**

Lecteur d'articles arXiv pensé pour les mathématiques : mise en page « papier AMS », énoncés et preuves navigables,
graphe des dépendances, notes et surlignages, feed des nouveautés trié selon votre profil, graphes de papiers liés, et
un assistant IA facultatif (Claude, Codex, Gemini ou un modèle local) qui ne voit que le texte de l'article : questions,
résumés et relectures critiques, éventuellement croisées entre deux assistants, chapitre par chapitre pour un livre, section par section pour un article.
Interface en français et en anglais.

Il fonctionne sous **macOS** et **Windows** (applications à télécharger) et sous **Linux** (depuis le code source).
Tout reste sur votre ordinateur : le serveur n'écoute que sur 127.0.0.1.

![Démo d'arXivReader : feed trié par pertinence, bibliothèque, lecteur avec aperçu des énoncés, surlignage et copie LaTeX, assistant IA, graphe des dépendances, articles liés](docs/demo.gif)

**Pour contribuer :** [CONTRIBUTING.md](CONTRIBUTING.md) et la [feuille de route](ROADMAP.md) (en anglais).

## Installer

| Système | Téléchargement | Configuration |
|---|---|---|
| macOS | `arXivReader.dmg` dans la [dernière version](https://github.com/seldon39/arxivreader/releases/latest) | Mac Apple Silicon, macOS 13 ou plus |
| Windows | `arXivReader-setup.exe` (installateur) ou `arXivReader-windows.zip` (portable) dans la [dernière version](https://github.com/seldon39/arxivreader/releases/latest) | Windows 10 ou 11, 64 bits |
| Linux | depuis le code source : voir [Linux](#linux) | Python 3.12 ou plus |

Les applications sont autonomes (Python et ses paquets sont inclus) : rien d'autre à installer. Elles vérifient une
fois par jour s'il existe une nouvelle version (Réglages → À propos) et affichent alors une pastille « Mise à
jour » en haut à droite ; la bibliothèque est conservée lors d'une mise à jour.

### macOS

Ouvrir `arXivReader.dmg` et glisser arXivReader dans Applications. Pour mettre à jour, remplacer l'application dans
Applications (la quitter d'abord). La première fois, macOS bloque l'application une fois : voir ci-dessous.

#### Si macOS refuse d'ouvrir l'application

L'application est libre, mais elle n'est pas signée par un compte développeur Apple (payant) ni « notarisée »
par Apple. Sur un autre Mac que celui qui l'a construite, la première ouverture affiche un message du type
*« arXivReader » n'a pas été ouvert — Apple n'a pas pu confirmer que « arXivReader » ne contenait pas de logiciel
malveillant…*. C'est le message habituel de macOS pour toute application non notarisée ; pour l'ouvrir quand
même :

1. Double-cliquer sur arXivReader dans Applications ; au message, cliquer sur **Terminé** (pas sur *Placer dans
   la corbeille*).
2. Ouvrir **Réglages Système → Confidentialité et sécurité** et descendre jusqu'à la section **Sécurité**.
3. À côté de *« arXivReader » a été bloqué pour protéger votre Mac*, cliquer sur **Ouvrir quand même**, confirmer
   avec le mot de passe ou Touch ID, puis **Ouvrir**.

macOS s'en souvient ; après une mise à jour (nouvelle copie téléchargée), il peut le redemander une fois. Sous
macOS 14 ou avant, clic droit (ou Contrôle-clic) sur l'application dans Applications → **Ouvrir** → **Ouvrir**
suffit aussi.

Ou, dans le Terminal, retirer la marque « téléchargé depuis Internet » de l'application (seulement pour une
application téléchargée depuis cette page) :

```bash
xattr -dr com.apple.quarantine /Applications/arXivReader.app
```

Rendre cette étape inutile est dans la [feuille de route](https://github.com/seldon39/arxivreader/issues/1).

### Windows

Lancer **`arXivReader-setup.exe`** : il installe arXivReader pour votre compte (sans droits d'administrateur),
l'ajoute au menu Démarrer (et au bureau si vous cochez la case) et le fait apparaître dans **Paramètres →
Applications**, avec un bouton **Désinstaller**. Pour mettre à jour, lancer le nouvel installateur : il met
l'application à jour sur place. Vous préférez ne rien installer (sur une clé USB, par exemple) ? Prenez
**`arXivReader-windows.zip`** : clic droit → **Extraire tout…**, puis double-cliquer sur `arXivReader.exe` dans le
dossier `arXivReader` ; pour mettre à jour, remplacer ce dossier.

L'application s'ouvre dans sa propre fenêtre, avec des onglets comme sur le Mac (Ctrl+T, Ctrl-clic sur un lien, le **+** de la barre d'onglets) ; les liens
vers d'autres sites s'ouvrent dans votre navigateur habituel. La bibliothèque est gardée dans
`%LOCALAPPDATA%\arXivReader`.

- Si Windows affiche *Windows a protégé votre ordinateur* : **Informations complémentaires**, puis **Exécuter quand
  même** (l'application est libre mais pas signée). L'antivirus peut aussi demander confirmation la première fois.
- L'application s'appuie sur WebView2, le moteur d'Edge inclus dans Windows 10 et 11 (s'il manque, sur un Windows
  allégé, l'application indique où l'installer).
- Une mise à jour ou une désinstallation ne touche jamais à la bibliothèque, rangée ailleurs.
- Pas encore sous Windows : l'avertissement de l'application Mac avant de quitter quand une réponse de l'IA ou une revue est en cours (fermer la fenêtre arrête le travail sans demander), « Copier une bibliothèque… », et un `.exe` signé.

### Linux

Pas encore d'application empaquetée : arXivReader tourne depuis le code source, dans le navigateur. Il faut Python 3.12
ou plus avec son module `venv` (sous Debian/Ubuntu, le paquet `python3-venv`), puis :

```bash
git clone https://github.com/seldon39/arxivreader.git && cd arxivreader && ./arxivreader
```

La première fois, le script crée l'environnement Python (`.venv/`, ~1 min), puis ouvre http://127.0.0.1:8710/ avec
`xdg-open` (la page ne fonctionne qu'ouverte ainsi : si elle dit que la session a expiré, relancer
`./arxivreader`) ; Ctrl+C arrête l'application. Autre Python : `PYTHON=python3.14 ./arxivreader`. Mise à jour : `git pull`,
puis `./arxivreader` de nouveau (l'application signale les nouvelles versions). Les tests tournent sous Linux avec
Python 3.12 à 3.15 à chaque poussée.

## Application Mac : construction

`macos/build.sh` construit `dist/arXivReader.dmg` (~200 Mo) : une application avec sa fenêtre (WebKit, comme
Safari), qui embarque Python et ses paquets. `macos/release.sh` la publie comme nouvelle version (après avoir
augmenté `VERSION` dans `app/version.py`) : étiquette Git, envoi sur GitHub, image disque jointe.

- Quitter (⌘Q) arrête aussi le serveur.
- Onglets : la barre d'onglets du Mac est toujours affichée, son « + » (ou ⌘T) ouvre la bibliothèque dans
  un nouvel onglet ; ⌘-clic (ou clic du milieu) sur un article, dans la bibliothèque, le feed ou un renvoi,
  l'ouvre dans un nouvel onglet en arrière-plan (⇧⌘-clic : au premier plan). De même pour un renvoi interne à
  l'article (théorème, équation, citation ; dans le HTML, le PDF, une réponse de l'IA, une note ou le bouton « Aller
  à l'endroit » d'un aperçu) : le même article, à cet endroit, dans un nouvel onglet, l'onglet courant ne bougeant
  pas. Un onglet glissé hors de la barre devient une fenêtre (deux articles côte à côte) ; ⌘N ouvre une nouvelle
  fenêtre.
- **Menus** refaits d'après les fonctions de l'app ; ce qui ne s'applique pas est grisé, et les libellés suivent l'état
  (« Afficher le HTML », « Masquer le sommaire », « Zoom avant » dans le PDF…). **Fichier** : importer depuis arXiv (⌘O) ou
  un PDF / TeX (⇧⌘O), ajouter l'article lu à la bibliothèque, copier son BibTeX, l'ouvrir sur arXiv, montrer son PDF dans
  le Finder, exporter ses notes (le fichier du bouton de l'onglet Notes), importer des notes, par exemple venues d'un
  autre ordinateur (comme dans les Réglages), exporter toute la bibliothèque en .bib (« Afficher la bibliothèque dans le Finder » ouvre le dossier des
  articles). **Édition** : rechercher dans l'article (⌘F), dans la bibliothèque (⌥⌘F), marque-page (⌘D). **Présentation** :
  HTML / PDF (⌥⌘P), sommaire (⌃⌘S), onglets du panneau (⌥⌘1…⌥⌘5), panneau (⌥⌘0), replier les preuves, zoom, largeur du
  texte. **Aller** : Bibliothèque, Feed, Recherche, Papiers liés (⌃⌘1…⌃⌘4), page précédente / suivante, énoncés (j / k / p
  rappelés). **Aide** : raccourcis clavier.
- Confirmation avant de quitter si une réponse de l'assistant IA est en cours ; onglets de la dernière session rouverts
  au lancement (seul l'onglet affiché se charge) ; « Rouvrir l'onglet fermé » (⌘⇧T) ; ⌘+ ⌘− ⌘0 (taille du texte, ou zoom du
  PDF) ; ⌘1…⌘9 (onglet par numéro) ; téléchargements enregistrés sans passer au Finder ; après un plantage répété de la
  page, un message et un bouton.
- Bouton **Afficher tous les onglets** à droite de la barre de titre, au-dessus du + des onglets (aussi ⇧⌘\\) ; en
  plein écran, la barre de titre et les onglets restent en place au-dessus de la page au lieu de glisser par-dessus.
- **Bibliothèque** : `~/Library/Application Support/arXivReader` (menu Fichier → Afficher la bibliothèque
  dans le Finder, qui ouvre le dossier des articles). Menu Fichier → Recopier une bibliothèque… : une bibliothèque existante (le dossier `library/`
  de ce projet, celle d'un autre Mac) remplace l'actuelle, mise de côté dans un dossier voisin ; quitter d'abord
  l'autre version. Ensuite, les deux ne partagent plus rien.
- **Connexion des assistants IA** : bouton *Se connecter…* / *Lancer dans le Terminal* dans l'onglet IA.
- Construire : outils en ligne de commande Xcode (`swiftc`), miniforge (`conda`, Python pris dans son cache) et
  `.venv` à jour (ses paquets sont recopiés). Construction dans `~/Library/Caches/arXivReader-build` (hors d'iCloud).

## Lancer depuis le code source

Sous Linux, voir [Linux](#linux) plus haut. Sur un Mac (développement) :

- **Double-clic** sur `ArXivReader.command` dans le Finder : une fenêtre Terminal s'ouvre, puis le navigateur.
  Fermer la fenêtre Terminal (ou Ctrl+C) arrête l'application.
- **Terminal** : `./arxivreader` depuis ce dossier.

La première fois, le script crée l'environnement Python (~1 min) dans `.venv.nosync/`, qu'iCloud ne synchronise
pas, avec `.venv` comme lien vers lui. L'adresse est http://127.0.0.1:8710/ ; le serveur n'écoute que sur cet ordinateur (pas sur le Wi-Fi).
Ouvrir la page par `./arxivreader` plutôt qu'en tapant cette adresse : le script lui transmet la clé de la session,
sans laquelle la page dit que la session a expiré.

## Ce que fait la version actuelle (étape 1 : lecteur structuré)

- Import par identifiant ou lien arXiv (`2608.24719`, `arXiv:2607.17203v1`, `https://arxiv.org/abs/…`).
- L'article est lu dans sa **version HTML officielle** (arxiv.org/html, sinon ar5iv), produite par LaTeXML
  à partir du TeX : formules en MathML, énoncés, preuves et renvois balisés.
  Sans version HTML, l'article se lit dans son PDF (voir plus bas).
- **Mise en page « papier AMS »** (classe amsart) : texte en Charter ou Computer Modern, formules
  rendues par **MathJax** (règles de TeX, polices Computer Modern, même rendu dans Safari, Firefox et
  Chrome) ; le MathML du navigateur reste disponible dans les réglages.
- **Commandes de police inconnues de LaTeXML** (`\EuScript`, `\scr`, `\EuFrak`, `\Bbb`…), que le HTML d'arXiv laisse
  en texte brut avant la lettre : la lettre s'affiche dans la police voulue, calligraphique, script, gothique ou
  ajourée. Une formule dont le texte contient un renvoi ou une citation (`\text{par \eqref{…}}`) est elle aussi
  composée par MathJax, et le renvoi reste un lien.
- **Dessin absent de la version HTML** (PSTricks… : LaTeXML n'en garde que les étiquettes) : un avertissement
  à sa place, avec un bouton « Voir dans le PDF ».
- **Affiliations des auteurs** sous le résumé, une ligne par auteur (nom, adresse, courriel), avec les notes de
  première page (financements, mots-clés, classification).
- **L'article dans les bases** : à côté de la pastille DOI de l'en-tête, les pastilles « MathSciNet » et « zbMATH »
  cherchent l'article dans le navigateur (zbMATH par DOI, sinon par numéro arXiv ; MathSciNet avec auteurs, titre,
  référence de revue et DOI dans sa recherche de citations). Ce sont des recherches : le site dit lui-même s'il ne
  trouve rien.
- **Formules copiées en LaTeX** : ⌘C sur une sélection copie ses formules en `$…$` (en ligne) et `\[…\]` (hors
  texte) au lieu des symboles de MathJax ; un bouton « TeX » fait de même dans la barre de sélection ; ⌥-clic sur
  une formule : son TeX seul.
- **Clic droit** sur une sélection ou une formule : surligner, surligner et ajouter une note, copier en LaTeX,
  copier le texte, ou demander à l'assistant IA (ailleurs, le menu du système reste).
- **Aperçu au survol** de tout renvoi (théorème, équation, référence, note) ; clic = aller à l'endroit,
  avec un bouton « Retour ».
- **Dans le PDF aussi** : au survol d'un lien du PDF (renvoi, citation), un extrait de la page visée, à partir de la
  ligne visée ; de même pour les renvois des réponses de l'IA quand on lit le PDF. Il faut un PDF avec des liens
  (hyperref) : c'est le cas de la plupart des PDF d'arXiv et des fichiers TeX compilés par l'application.
- **Preuves repliables** ; les preuves écrites à la main (« *Proof.* … □ ») sont repérées automatiquement.
- **Panneau Structure** : liste des énoncés (filtres par type), dépendances d'un énoncé
  (utilise / utilisé par / cite, chaîne complète), **graphe** des dépendances (plein écran par l'icône en haut à droite ; un clic à côté de l'énoncé choisi le désélectionne).
- Signalement du **texte invisible** (blanc, minuscule, masqué) éventuellement présent dans l'article. Dans un PDF, le texte
  simplement non affiché (couche de texte d'un scan, texte découpé, calque masqué) n'est pas transmis à l'IA et fait
  l'objet d'une note discrète, sans l'avertissement.
- Reprise de la lecture à l'endroit quitté ; réglages : langue FR/EN, thème clair/sombre/système,
  taille du texte (jusqu'à 178 %, avec une colonne plus large sur grand écran), largeur de lecture (de « Étroite » à « Pleine » pour les grands écrans), preuves repliées par
  défaut ; taille et largeur du texte aussi dans la barre du lecteur (A−/A+ et deux boutons de largeur).
- Mise en page adaptée à la largeur : 3 colonnes (≥ 1280 px), 2 (≥ 900 px), 1 colonne avec tiroirs.
- **Longs articles légers** : les sections à plus d'un écran de la fenêtre ne sont pas dessinées, et le sont de
  nouveau avant d'arriver à l'écran (sur un long article plein de formules, environ un tiers de la mémoire).
- **Position de lecture jamais perdue** : aussi dans les PDF importés et les fichiers TeX, à la ligne près en HTML,
  enregistrée à la fermeture de l'onglet.
- **Retour / avant** : ⌥← et ⌥→ ramènent à l'endroit quitté, en HTML comme dans le PDF (liens internes du PDF compris).
- **Touches de lecture** : `j` / `k` énoncé suivant / précédent (aussi `]` / `[`), `p` plier ou déplier la preuve de
  l'énoncé lu, `?` la liste des raccourcis.
- **Bandeau « Preuve du … »** pendant la lecture d'une preuve (survol : l'énoncé ; clic : y aller) ; l'énoncé
  correspondant est marqué dans le panneau.

Les dépendances viennent des renvois (`\ref`, `\eqref`, `\cite`) dans l'énoncé et dans sa preuve :
un argument utilisé sans renvoi explicite n'apparaît pas.

## Recherche

L'onglet « Recherche » interroge tout arXiv (interface publique export.arxiv.org/api), avec les options de
sa recherche avancée : critères par champ (tous les champs, titre, auteur, résumé, commentaires, référence de
journal, catégorie, numéro de rapport, identifiant) reliés par ET / OU / SAUF, « expression exacte » entre
guillemets (hors guillemets et noms d'auteurs, les mots courants de l'anglais comme « the », « of », « is » sont
laissés de côté : arXiv ne les indexe pas, et en exiger un ne donnait aucun résultat ; plusieurs mots tapés tels quels comptent aussi comme une expression, et
un article dont le titre est exactement le texte tapé passe en tête de page), catégories (vos catégories du feed proposées, d'autres ajoutées), articles croisés compris ou
non, période de soumission (12 derniers mois, une année, une période), tri par pertinence, par date, ou
« Pour vous » (les 200 résultats les plus pertinents pour arXiv, reclassés selon votre profil comme le feed),
pages de 25 résultats. Les résultats se présentent comme le feed (pertinence pour votre profil, avis, ajout
à la bibliothèque, ⌘-clic pour un nouvel onglet). Non proposés, faute de prise en charge par l'interface
d'arXiv : DOI, ORCID, classes MSC/ACM, licence. Une requête au plus toutes les 3 s, comme arXiv le demande.

## Papiers liés

L'onglet « Papiers liés » (à la manière de Connected Papers) montre les articles les plus proches d'un
article (100 avec une clé d'API Semantic Scholar, 40 sans ; un graphe gardé d'avant la clé est reconstruit à
l'ouverture), choisi par son lien arXiv, dans la bibliothèque (menu, ou bouton ⊙ de chaque carte), depuis le lecteur (bouton graphe de la barre
d'outils : nouvel onglet), ou glissé dans le
cadre ; « Lire l'article » et « Partir de cet article » ouvrent un nouvel onglet. Candidats : ses références, les articles qui le citent et ceux que ces voisins citent souvent (Semantic
Scholar ; pour un article récent dont Semantic Scholar n'a pas encore les références, celles d'OpenAlex, retrouvées
chez Semantic Scholar ; pour un article que Semantic Scholar ne connaît pas, ses références et les articles qui le
citent d'après OpenAlex ; la ligne de l'article le dit) ; proximité : références communes et articles qui les citent ensemble, rapportées à la taille des
listes (un classique cité partout n'écrase pas un travail proche). Avant le calcul, les fiches d'un même article
sont réunies : même identifiant arXiv, ou même DOI (casse ignorée) avec des années voisines et des titres ou des
auteurs concordants, quelle que soit l'année ; les noms d'un auteur sont ramenés à une seule forme d'après son
identifiant Semantic Scholar, en alphabet latin quand l'une des fiches en a une. Onglets : le graphe, les travaux antérieurs
(les plus cités par les articles du graphe : souvent les travaux fondateurs) et les travaux dérivés (ceux qui
citent le plus d'articles du graphe : synthèses, travaux récents) ; en choisir un fait ressortir les articles
du graphe qui lui sont liés. Graphe : plus deux articles
sont proches, plus ils sont rapprochés ; seuls les liens les plus forts de chaque article sont tracés, tous ceux de l'article choisi apparaissent ; taille selon les citations, couleur selon le thème ou l'année (choix « Couleur » au-dessus du graphe), pastille cochée pour ceux de la
bibliothèque ; pincement du trackpad (ou ⌘ + molette, ou boutons − +) pour zoomer, glisser le fond pour se déplacer ; le graphe s'agrandit à toute la fenêtre (Échap pour revenir, touches + − 0). Aucun
article n'est choisi à l'ouverture du graphe ; un clic dans le vide annule le choix. L'article choisi se lit, s'ajoute à la
bibliothèque, se range dans un dossier (ou s'y glisse), ou devient le point de départ d'un nouveau graphe. Un
graphe est gardé quinze jours (« Reconstruire » pour le refaire). La construction prend de quelques secondes à
plusieurs minutes sans clé d'API Semantic Scholar (quota partagé) ; elle se fait en arrière-plan, son étape s'affiche, et
« Annuler » l'arrête.

**Thèmes** : les articles du graphe sont regroupés par domaine de recherche, d'après les seuls liens (aucune
requête, aucune IA), et nommés par des groupes de mots de leurs titres. Un domaine homogène reste un seul thème (les
couleurs reviennent alors aux années), et les références de fond peu liées au reste (manuels, articles d'un autre
domaine) vont dans « Autres » plutôt que de former un thème. La légende (repliable) et la liste groupée montrent les
thèmes ; un clic sur un thème fait ressortir ses articles. Les liens ne séparent pas des domaines que seul le sujet
distingue (les métriques équilibrées parmi des articles sur le noyau de Bergman, par exemple) : avec un assistant IA
connecté, « Thèmes par l'IA » lui demande une fois de choisir et de nommer les thèmes (titres, premiers auteurs,
années et nombres de citations sont envoyés, rien d'autre), et le choix « Thèmes » passe des thèmes automatiques à
ceux de l'IA, gardés avec le graphe (« Refaire » pour redemander).

**Copier pour une IA** (en haut du graphe) : le graphe mis en texte Markdown va dans le presse-papiers, à coller dans
une conversation avec l'IA de votre choix (claude.ai, ChatGPT, Le Chat…) pour poser des questions sur les références
principales ou sur les problèmes à l'interface des thèmes. Rien n'est envoyé à une IA par l'application. Le texte contient
l'article d'origine et son résumé, les thèmes affichés (automatiques ou de l'IA), chaque article (auteurs, année, titre,
arXiv/DOI, citations, proximité, lien direct, articles les plus liés), les travaux antérieurs et dérivés, puis une
sélection de 15 articles (20 pour un graphe de plus de 40) avec leur résumé et sa source ; le texte dit que les autres
articles n'ont que leur titre et leurs métadonnées, et qu'un résumé est une annonce des auteurs. Un article sans arXiv ni
DOI garde son identifiant Semantic Scholar. Sélection : importance d'un article = moitié
proximité avec l'article d'origine, moitié citations par an depuis la parution (échelle logarithmique : un
article récent déjà cité passe devant un classique que l'IA connaît sans doute) ; chaque thème reçoit au moins une place,
puis des places selon son poids (somme de l'importance de ses articles), et donne ses articles les plus importants.
Résumés pris dans la bibliothèque, sinon sur arXiv, Semantic Scholar, puis OpenAlex (d'après le DOI, pour les articles
anciens publiés en revue). Chaque article qui a un DOI ou un identifiant arXiv est comparé à sa fiche d'OpenAlex (par
lots de 50 DOI) : les écarts forts (année, nombre d'auteurs, citations, DOI d'une autre œuvre) sont signalés tels quels
dans le texte, jamais corrigés en silence ; un DOI inconnu de doi.org ou attribué à une autre œuvre n'est remplacé que
si OpenAlex en confirme un autre (même titre ou mêmes auteurs), et le texte le dit ; le message de confirmation donne
le nombre d'articles signalés. Dans le panneau d'un article du graphe, « Épingler pour la copie IA » l'inclut toujours,
avec son résumé, dans la sélection (épingles gardées par graphe sur cet ordinateur).

## Dossiers

Dans la bibliothèque, une rangée de dossiers précède la liste complète des articles (qui reste affichée).
Un clic sur un dossier le déroule juste dessous, avec ses articles ; « Renommer », « Supprimer le dossier »
(annulable ; ses articles restent dans la bibliothèque) et « Fermer » ; ses boutons « Tri » et « Filtres » proposent les mêmes
choix que ceux de la bibliothèque (sans le filtre par dossier), le tri ajoutant la pertinence pour votre profil (calculée comme pour le feed, un article n'étant
pas comparé à lui-même), et une recherche par mots réduit la liste du dossier (titre, auteurs, résumé,
identifiant, catégories). Le bouton dossier de chaque article
ouvre « Ranger dans… » : dossiers à cocher, ou création d'un dossier. On peut aussi glisser un article (par son
titre) sur un dossier ou dans le dossier ouvert, depuis la bibliothèque, le feed, la recherche, une autre fenêtre
d'arXivReader, ou un lien arXiv venu d'ailleurs (Safari…) ; un article pas encore dans la bibliothèque y est
d'abord importé. Déposé sur la liste générale (« Autres articles »), un article du feed ou de la recherche
est ajouté à la bibliothèque, hors dossier. Un article glissé qui s'attarde sur un onglet de la barre d'onglets ouvre
cet onglet (pour le déposer dans sa page) ; déposé sur « Bibliothèque » en haut, il y est ajouté et la bibliothèque
s'ouvre dans un nouvel onglet ; sur « Papiers liés », son graphe s'ouvre dans un nouvel onglet. Le bouton ☐ de chaque carte (bibliothèque, dossiers, feed, recherche) sélectionne plusieurs
articles : une barre en bas propose « Ranger dans… », et glisser l'un d'eux les emporte tous. Une fois des
articles rangés, la liste générale devient « Autres articles » (ceux d'aucun dossier) ; le champ de recherche et
« Filtres », au-dessus des dossiers, portent sur toute la bibliothèque, et leurs résultats passent avant les dossiers. Un article peut être dans plusieurs
dossiers, affichés en fin de sa ligne ; « Filtres » permet aussi de réduire la liste à un ou plusieurs dossiers.
« Tri » ordonne les articles par dernière lecture, ajout, publication, ou par ordre alphabétique (titre ou
premier auteur, A → Z ou Z → A, les dossiers étant alors rangés par nom dans le même sens).

## Recherche dans la bibliothèque

Le champ de recherche de la bibliothèque (« Rechercher dans la bibliothèque : titres, auteurs, texte des articles,
notes… ») filtre les cartes sur les titres, auteurs et autres métadonnées et, à partir de 3 caractères, cherche aussi
dans le texte des articles et dans vos notes. Sous les filtres, « Dans le texte et les notes (n) » liste les résultats
groupés par article : notes et surlignages d'abord, puis passages du texte, trois au plus par article. Chaque résultat
donne sa nature (Note, Surlignage, Énoncé, Texte), l'énoncé ou la section où il se trouve (ou « PDF, p. n ») et un
extrait avec ses formules ; un clic ouvre l'article à cet endroit, et un surlignage, une note libre ou une annotation
du PDF s'ouvre dans sa propre vue (HTML ou PDF). La recherche ignore accents et majuscules, trouve les mots dans les
formules (leur TeX), couvre les PDF importés (par page) et les notes des anciennes versions d'un article (signalées
« · version k »). 200 résultats au plus. Plusieurs mots doivent tous être dans l'article ; "une expression exacte" entre
guillemets est cherchée telle qu'écrite ; les formules sont trouvées malgré les espaces et les accolades ; les articles lus
dans leur PDF sont inclus, source TeX comprise.

## BibTeX et références

- **Copier le BibTeX** de l'article lu, sur les cartes de la bibliothèque, pour une sélection ou un dossier (« Exporter en
  .bib »), et sur une référence de bibliographie reconnue par son identifiant arXiv ou son DOI. Construit hors ligne d'après
  ce qui est enregistré : `@article` seulement si la revue est connue, rien n'est inventé.
- **Références vers la bibliothèque** : « + Bibliothèque » sur une référence qui a un identifiant arXiv ; « Ajouter les n
  références arXiv à la bibliothèque », sous le titre de la bibliographie (une par une, arrêt possible). Ces deux boutons,
  comme le signet du lecteur et « + Bibliothèque » dans l'aperçu d'une référence, demandent où ranger l'article : la
  bibliothèque seulement, un dossier existant ou un nouveau dossier.

## Zotero

Réglages, rubrique « Zotero » : avec une clé personnelle de l'API web de Zotero (créée sur
zotero.org/settings/keys/new, accès à la bibliothèque en écriture), la bibliothèque et les dossiers se
synchronisent dans les deux sens avec une collection « arXivReader » de Zotero, dont chaque dossier est une
sous-collection. Un article ajouté, rangé ou retiré d'un côté l'est de l'autre ; un élément Zotero rangé dans
« arXivReader » avec un identifiant arXiv est importé d'arXiv. Aucun élément Zotero n'est supprimé : un article
retiré est seulement sorti de ces collections (ses autres collections restent), et un article déjà dans Zotero est
repris, pas dupliqué. Supprimer un dossier supprime sa sous-collection (pas ses éléments), et inversement.
Synchronisation automatique (réglage « Synchroniser automatiquement ») peu après chaque changement et toutes les dix
minutes, ou « Synchroniser maintenant ». Par prudence, une synchronisation automatique qui retirerait beaucoup
d'articles d'un coup (ou verrait disparaître des sous-collections) ne change rien et attend « Synchroniser
maintenant ». `ARXIVREADER_NO_ALERTS=1` coupe aussi la synchronisation automatique (essais).

## Parus en revue

Dans la bibliothèque et le feed, « Filtres » → *Parution en revue* garde les articles parus en revue, ou ceux qui
ne sont pas signalés comme tels ; la revue s'affiche sur la carte (« Paru : … »). D'après la référence (ou le
DOI) indiquée sur arXiv par les auteurs, sinon d'après Semantic Scholar, interrogé par lots et redemandé après
30 jours pour un article encore non signalé. Beaucoup d'auteurs ne mettent pas arXiv à jour : un article non
signalé n'est pas forcément inédit.

## Premier lancement

L'interface démarre dans la langue de macOS (le français s'il vient en premier, sinon l'anglais) ; l'assistant
ci-dessous permet de passer aussitôt du français à l'anglais, comme les réglages ensuite.
Quand la bibliothèque et le profil sont vides (installation neuve), un assistant retrouve vos articles sur arXiv
(identifiant d'auteur arXiv ou ORCID, le plus sûr ; ou nom : les homonymes au prénom différent ou d'un autre
domaine sont décochés d'office, à vous de décocher les autres), propose les catégories du feed
(d'après vos articles) et les auteurs à suivre (coauteurs, auteurs les plus cités par vos articles), puis remplit
le profil ; il peut aussi ajouter vos articles à la bibliothèque. Relancé depuis le Profil (« Assistant de
démarrage »).

## Feed (étape 2)

Menu **Feed** en haut, quatre onglets :
- **Nouveautés arXiv** : annonces quotidiennes des catégories suivies (math.DG, math.CV, math.SP,
  math-ph par défaut, modifiables dans les réglages), **triées par pertinence pour votre profil**,
  avec la raison affichée (« auteur suivi », « proche de … », mot-clé) ; les articles peu pertinents
  sont réduits à une ligne (clic pour déplier). Un clic sur le titre ouvre l'article sans l'ajouter à la
  bibliothèque (cache vidé après 30 jours sans lecture) ; le **signet** l'ajoute ou l'en retire
  (aussi dans la barre du lecteur). En tête : les nouveaux articles des **auteurs suivis**,
  même hors de vos catégories, puis les **nouvelles versions d'articles de votre bibliothèque** : ceux dont arXiv a
  publié depuis 45 jours une version pas encore installée, avec le changement (« v1 → v2 »), la date et le
  commentaire des auteurs ; « Mettre à jour vers la v2 » l'installe (voir [Versions d'un
  article](#versions-dun-article)). arXiv est interrogé au plus toutes les six heures (« Mettre à jour » l'interroge
  à nouveau) ; un réglage masque cette section, qui n'envoie aucune notification. Ces sections, comme « Citent vos
  articles », sont repliées par défaut : un clic sur l'intertitre en ouvre une, et votre choix est gardé. Un homonyme (même nom, autre personne) ? 👎 sur son article → « Pas ce … (homonyme) » :
  l'article n'est plus signalé, et l'auteur peut n'être suivi que dans les catégories des articles gardés (modifiables
  sous son nom, dans le Profil). Tri « Ordre arXiv » possible. 👍 / 👎 affinent le tri. Les flèches de part et d'autre de la date
  d'annonce mènent aux jours précédents ; au-delà d'une semaine, ils viennent de l'API de recherche
  d'arXiv, qui donne les nouveaux articles et les croisés mais pas les nouvelles versions.
- **Recommandations** : Semantic Scholar (API publique, sans compte), à partir du profil et des 👍.
- **Profil** : vos articles, articles et livres de référence, auteurs suivis, mots-clés, en rubriques
  repliables (fermées par défaut, état gardé) avec une recherche dans chacune.
  « Pré-remplir » le construit à partir de la bibliothèque et des bibliographies de vos articles
  (auteurs cités au moins deux fois, prénom complet retrouvé sur arXiv ; livres cités ; mots-clés).
  Les références de vos articles servent aussi, en arrière-plan.
- **Importer** : coller un e-mail de Scholar Inbox ou de Semantic Scholar, une liste de liens ou un
  export BibTeX ; les identifiants arXiv sont repérés puis importés en lot.

Calcul de la pertinence (app/relevance.py) : proximité de vocabulaire (TF-IDF des titres et résumés)
et proximité de sens (vecteurs SPECTER de Semantic Scholar, comparés au lot du jour), meilleure
référence du profil ; + auteurs suivis, mots-clés ; − proximité avec les articles 👎.
Une clé d'API Semantic Scholar (gratuite, facultative) évite les limitations de requêtes.
Le cache du feed est élagué au lancement : les annonces de plus de 60 jours disparaissent, sauf les articles de la
bibliothèque ou lus, notés 👍 / 👎, ou qui citent les vôtres ; un jour élagué est redemandé à arXiv si l'on y revient.

## Où sont les preuves

Une preuve est rattachée à son énoncé quand elle le suit (environnement *proof* ou « *Proof.* … □ »),
quand son titre y renvoie (« Proof of Lemma 4.4 »), ou quand une section entière lui est consacrée
(« 4.2. Proof of Theorem 1.3 » ; l'énoncé affiche alors « → Preuve au § 4.2 »). Un énoncé dont le titre
cite une référence (« Theorem 3.2 ([12, Theorem 4.3]) ») est marqué *cité* ; un énoncé justifié par la
phrase qui le précède (« The following corollary is a consequence of (2.6) ») ou qui le suit
(« This follows from Lemma 2.1 ») est marqué *justifié dans le texte*. Sinon : *preuve non repérée*.
Si la détection se trompe ou ne trouve rien : onglet Dépendances, **Indiquer la preuve** — une section
de l'article, un passage choisi dans le texte (cliquer le premier puis le dernier paragraphe), *immédiat*
ou *admis* ; *Détection automatique* annule ce choix. Le choix est gardé avec les notes de l'article et
compte pour les dépendances et pour Claude.
Les articles déjà importés sont ré-analysés automatiquement quand cette analyse change.

## D'un article à l'autre

Quand une référence de la bibliographie est un article lu ici (même identifiant arXiv, même DOI, ou titre
retrouvé dans la référence), « [12, Theorem 4.3] » affiche au survol le Theorem 4.3 de cet article, avec un
bouton pour l'ouvrir à cet endroit ; dans la bibliographie, une pastille « Ouvrir l'article ». Les deux l'ouvrent
dans un nouvel onglet, l'article lu reste dans le sien (⌘-clic : en arrière-plan).
Les identifiants arXiv de la bibliographie (« arXiv:2101.00001 ») ouvrent l'article cité dans un nouvel onglet
(⌘-clic : en arrière-plan), qu'il soit dans la bibliothèque ou non ; l'article lu reste dans le sien.

Chaque référence de la bibliographie se termine par une ligne de liens qui la retrouvent, reprise dans son aperçu au
survol :
- **Chercher sur arXiv**, pour une référence sans numéro arXiv : arXivReader demande à Semantic Scholar sa version
  arXiv (par son DOI, sinon par son titre, qui doit figurer dans la référence), puis ouvre la page Recherche dans un
  nouvel onglet sur ce numéro arXiv, ou à défaut sur le titre et le premier auteur devinés, et lance la recherche ;
  vous pouvez la corriger (dans les applications Mac et Windows, ⌘-clic ou Ctrl-clic ouvre l'onglet en arrière-plan).
- **DOI** (si la référence en a un et n'y renvoie pas déjà), **MathSciNet** (le texte de la référence dans sa
  recherche de citations) et **zbMATH** : une recherche zbMATH remplie avec le premier auteur et le titre ; au survol
  (ou au clavier), arXivReader demande le document à la recherche de citations de zbMATH et, quand zbMATH le trouve
  sûrement, le lien mène directement à sa page (son info-bulle indique le numéro Zbl).

Ces liens s'ouvrent dans le navigateur, seulement au clic ; une référence qui est un article déjà lu ici (dans la
bibliothèque ou simplement ouvert) commence la ligne par « Ouvrir l'article » au lieu de « Chercher sur arXiv ». La ligne ne fait pas partie du texte :
elle n'est pas sélectionnée avec lui et ne déplace pas les surlignages.

## Versions d'un article

Chaque version arXiv d'un article garde son texte, ses notes et ses réponses IA. Dans le lecteur, la pastille
« arXiv:ID · version n » (dans la ligne de l'article, en tête du HTML et sur une ligne au-dessus du PDF) (info-bulle « Versions de cet article sur arXiv ») ouvre un menu qui liste toutes les versions, de la
dernière à la 1, avec leur nombre de notes et de réponses IA, et indique celle en cours de lecture, la dernière et
celles à télécharger. Choisir une version l'ouvre ; une version absente de cet ordinateur est téléchargée en
arrière-plan. Si arXiv ne répond pas, le menu ne montre que les versions de cet ordinateur.

Mettre à jour un article (menu Version, « Mettre à jour depuis arXiv » sur sa carte, ou le feed) installe la nouvelle
version sans notes : vos notes restent sur la version précédente, qui s'ouvre depuis le menu (« Mis à jour en
version 2. Vos notes restent sur la version 1 : ouvrez-la depuis le menu Version. »). Une ancienne version s'ouvre
dans sa propre page, avec le numéro de version dans le titre de l'onglet et une ligne « Vous lisez la version k.
Dernière version installée : version n » qui mène à la version principale ; elle ne peut pas être ajoutée seule à la
bibliothèque. Des notes importées d'un autre ordinateur vont sur la version où elles ont été prises, téléchargée au
besoin. Une page du lecteur restée ouverte sur une version remplacée entre-temps dans un autre onglet n'y ajoute plus ni
notes, ni états de lecture, ni questions à l'IA : un message propose de la recharger. Les notes exportées d'une ancienne version portent son numéro (« 0806.2370v1 … »).

## Articles sans version HTML

Quand arXiv ne propose pas de version HTML, l'article se lit dans son PDF, affiché dans le lecteur.
Le PDF est affiché par pdf.js (Mozilla), intégré à l'application : il indique la page lue, si bien que
le passage du PDF au HTML (sélecteur « HTML | PDF ») revient au même endroit, et que la position de
lecture est gardée aussi en lisant le PDF. Les scripts contenus dans les PDF ne sont jamais exécutés.
Énoncés, preuves, dépendances, graphe et bibliographie sont tirés de la source TeX (environnements
`\newtheorem`, aussi dans un `.sty` du dossier de l'article ou fournis par la classe du document, numérotation simulée, `\ref`/`\eqref`/`\cref`) ; un énoncé choisi mène à sa page du PDF
(ancres de hyperref, sinon recherche du texte). Comparé à la version HTML sur 42 articles : 99 % des
énoncés et 97 % des liens retrouvés. Un article importé avant cette version : bouton « Mettre à jour
depuis arXiv » de sa carte dans la bibliothèque.
Un article déposé sur arXiv en PDF seul, sans source TeX (« PDF seulement »), se lit aussi dans son PDF, avec
surlignages, notes et Claude sur son texte extrait, comme un PDF de l'ordinateur, mais sans énoncés ni dépendances.

## PDF de l'ordinateur

Les articles absents d'arXiv (versions publiées, thèses, notes) peuvent rejoindre la bibliothèque : bouton
« Importer un PDF… » à côté d'« Importer », ou glisser des fichiers PDF sur la barre d'import ou la bibliothèque. Titre et auteurs
viennent du PDF (ses métadonnées, sinon sa première page), sont proposés à la vérification à l'import, et se
corrigent ensuite depuis le lecteur ou la carte de l'article (« Modifier titre et auteurs »). Le PDF se lit dans le lecteur avec surlignages, notes et Claude (questions sur un passage
sélectionné, ou sur tout l'article à partir de son texte extrait). Pas d'énoncés, de dépendances ni de
bibliographie (pas de source TeX). Un PDF téléchargé d'arXiv (tampon « arXiv:… [catégorie] date » sur ses premières pages ; une simple citation d'un numéro arXiv n'en est pas un)
n'est pas importé d'emblée : l'application propose d'abord d'importer à la place sa version arXiv, qui offre
toutes les fonctions (pas de doublon). Sinon, si son DOI ou son titre est retrouvé sur arXiv (Semantic
Scholar), elle propose d'ouvrir la version arXiv après l'import. Le fichier reste sur l'ordinateur, dans le
dossier de la bibliothèque.

## Fichiers TeX (articles ou livres en cours d'écriture)

Le même bouton (« Importer un PDF ou un fichier TeX… ») prend aussi le fichier `.tex` principal d'un document en
cours d'écriture, pour le relire avec toutes les fonctions du lecteur ; dans l'application, on peut aussi glisser le
fichier sur la barre d'import ou la bibliothèque (avec le `.pdf` du même nom, celui-ci est lu tel quel au lieu de
compiler). L'application le compile avec latexmk (sinon
pdflatex, BibTeX ou Biber, puis pdflatex), dans un dossier de travail à elle : rien n'est écrit dans votre dossier.
Énoncés, preuves, dépendances et bibliographie sont lus dans la source, et Claude reçoit la source TeX. Les `.bib`
sont cherchés dans le dossier du fichier, puis dans votre installation TeX ; un `.bib` introuvable est signalé et
peut être choisi à la main (retenu). **Recompiler et recharger** (barre du lecteur) relit la source : les notes
d'un énoncé le suivent (retrouvé par son `\label`, sinon par son texte), et les passages surlignés sont retrouvés là où ils ont bougé.
Quand une modification laisse des notes sans place (énoncé sans `\label` dont le texte a été réécrit, passage surligné
dans le PDF qui a changé ou disparu), le bilan de compilation le dit (« Le texte a changé : n note(s) n'ont plus leur
place… ») avec un bouton « Demander à l'IA » : il écrit « Adapte mes notes à la nouvelle compilation. » dans l'onglet
Questions, sans l'envoyer. L'assistant compare la nouvelle source à la précédente et propose les notes déplacées ou
adaptées ; une proposition appliquée remplace l'ancienne note et garde son état de lecture, et « Annuler » remet les
anciennes notes. Marque-pages, notes libres et zones encadrées du PDF ne sont pas concernés. L'onglet
Énoncés commence par des vérifications : erreurs LaTeX, renvois et citations non définis, énoncés sans preuve
trouvée, lemmes jamais utilisés. Un livre (avec `\chapter`) a ses énoncés classés par chapitre, et le graphe montre
un chapitre à la fois. Sans TeX (MacTeX, MiKTeX ou TeX Live), le PDF compilé à côté du fichier (`main.pdf` pour
`main.tex`) est lu tel quel. Le fichier se choisit dans la fenêtre de l'application (son chemin est gardé pour le
recompiler). Comme latexmk dans un terminal, la compilation suit le `latexmkrc` du dossier s'il en a un : n'importez
que des documents de confiance.

La compilation produit aussi le fichier SyncTeX (gardé à côté du PDF), qui relie les lignes de la source aux positions
du PDF ; un fichier TeX importé avant doit être **recompilé** une fois pour l'avoir.

**Copie .tex annotée** (onglet Notes, « Copie .tex annotée… », fichiers TeX importés seulement) : télécharge une copie
.zip du projet où vos notes sont insérées à côté de ce qu'elles concernent ; le projet d'origine n'est jamais modifié.
Seuls les fichiers utilisés par l'article sont copiés : sa source, les fichiers qu'elle nomme (figures,
bibliographie…, aussi par `\graphicspath` ou par une macro qui ajoute le dossier), ceux lus par la dernière
compilation, les classes et styles ; les autres fichiers du dossier (brouillons, données…) sont laissés de côté, et
la fenêtre et le LISEZMOI de la copie disent combien. Deux formes : **commentaires %** (chaque note un bloc `% [arXivReader] … % [/arXivReader]`, le PDF
compilé ne change pas) ou **notes en marge** (les mêmes commentaires plus une note courte en marge, avec le paquet
todonotes chargé dans le préambule de la copie). Options des notes en marge : une marge agrandie (texte décalé à
gauche, page élargie à droite si besoin ; les coupures de lignes et de pages restent celles de l'original) et les
notes longues renvoyées dans une dernière section « Notes de relecture (arXivReader) », la marge en montrant le début
et un renvoi (deux passes de LaTeX nécessaires). Formules, environnements `amsmath` et symboles Unicode des notes sont
rendus en LaTeX ; les numéros écrits dans une note (« (4.75) », « Lemma 4.2 », « [2] ») deviennent `\eqref`, `\ref`
et `\cite` d'après les étiquettes de la dernière compilation. Une note va avant l'énoncé ou la preuve qu'elle
concerne, à son texte pour un passage surligné, près de sa position (grâce à SyncTeX, approchée) pour une zone
encadrée ou une note épinglée ; fiche de lecture, marque-pages et notes impossibles à placer vont dans un bloc en tête
du fichier principal : aucune note n'est perdue. La fenêtre indique avant le téléchargement combien de notes sont
placées exactement, approximativement ou en tête. L'archive contient un `LISEZMOI-arXivReader.txt` (résumé,
avertissements, comment retirer les notes : chercher `[arXivReader]`). Les fichiers lus hors du dossier du projet ne
sont pas copiés (la fenêtre le signale).

## Version HTML expérimentale (LaTeXML)

Un fichier TeX importé, ou un article d'arXiv sans version HTML mais avec sa source TeX, s'ouvre dans son PDF. Le
bouton **HTML β** en fait une version HTML sur votre ordinateur avec [LaTeXML](https://math.nist.gov/~BMiller/LaTeXML/)
(l'outil qu'arXiv utilise pour ses propres pages HTML), à la demande seulement. La première fois, une courte note dit
qu'elle est expérimentale et peut contenir des erreurs (formules, figures, numérotation) : le PDF fait foi. La
conversion se fait en arrière-plan (de quelques secondes à quelques minutes) pendant qu'on lit le PDF ; la version
HTML s'ouvre ensuite, avec les mêmes notes sur les énoncés que dans le PDF. Elle est gardée jusqu'à la prochaine
compilation du fichier TeX ou une nouvelle version sur arXiv. Pour un article d'arXiv, les extensions de LaTeXML jointes à la source (`.ltxml`, `.latexml`), qui sont des programmes, sont ignorées. Les figures pgfplots (courbes, surfaces), que LaTeXML
met très longtemps à calculer, sont remplacées par une mention renvoyant au PDF. Les figures au format PDF sont
d'abord converties en images (par macOS lui-même, ou par le Ghostscript fourni avec TeX sous Windows) ; une
bibliographie perdue est refaite d'après le `.bbl` (celui de la compilation, ou celui que fait BibTeX). Il faut LaTeXML : `brew install
latexml` sur Mac, `apt install latexml` sous Linux ; sous Windows, quelques étapes (Perl, puis LaTeXML), voir
[son guide](https://math.nist.gov/~BMiller/LaTeXML/get.html).

## Citations de vos articles

Une fois par jour, Semantic Scholar donne les articles qui citent ceux du profil (« Mes articles ») ; les
nouveaux apparaissent dans « Citent vos articles » sur le feed, comptent dans la pastille et, si le réglage
le permet, déclenchent une notification macOS (un clic ouvre l'article citant).

## Auteurs suivis : alertes

Tant qu'arXivReader est lancé, il vérifie toutes les 3 heures (et une minute après le lancement) les
nouveaux articles des auteurs suivis du profil : notification macOS pour chacun (réglage « Me notifier
quand un auteur suivi publie »), pastille sur « Feed », et point rouge devant le titre de la carte
(« Non vu » au survol) jusqu'à ce qu'elle ait été affichée. Un clic sur la notification ouvre l'article dans un
nouvel onglet ; au-delà de trois articles, une seule notification, qui ouvre le feed. À la première
notification, macOS demande d'autoriser celles d'arXivReader. Sous Windows, la notification s'affiche au nom
de PowerShell et un clic n'ouvre pas encore l'application.

## Notes et annotations (étape 3)

- **Surligner** : sélectionner un passage (formules comprises) ; une barre propose 4 couleurs et
  « ajouter une note ». Un clic sur un surlignage permet de changer sa couleur, sa note, ou de le supprimer.
- **Dans le PDF** (articles lus dans leur PDF, PDF importés) : la même barre sur un passage sélectionné, plus
  « Demander à Claude » et « Copier le texte » ; ces surlignages figurent dans l'onglet Notes avec leur page.
- **Zones d'un PDF** (formules, figures, articles numérisés dont les formules n'ont pas de texte sélectionnable) :
  ⌥ + glisser (Alt + glisser sous Windows), ou le bouton zone de la barre du PDF, puis la même barre : surlignage
  et note (vignette dans l'onglet Notes), « Demander à Claude » avec l'image de la zone, ou « Copier la zone en LaTeX »
  (Claude la transcrit). Ces deux derniers seulement avec un assistant qui lit les images (Claude, Codex, Gemini).
  Dans un PDF sans texte (scan), chaque question part aussi avec les pages autour, en images (7 avant, 3 après la
  zone, ou la page affichée) : l'assistant connaît ainsi les notations et les résultats qui précèdent.
- **Documents longs** (livres, au-delà de 150 pages environ) : l'assistant reçoit le début (sommaire, introduction,
  notations) et une fenêtre autour de la question (page de la zone ou page qu'on lit, sinon énoncé ou passage cité),
  plus avant qu'après ; les pages omises sont signalées. Un article sous la limite de taille (environ 400 000 caractères, quelques centaines de pages ; environ 70 000 avec un modèle local) part en entier ; au-delà, la règle est celle des livres.
- **Livres, chapitre par chapitre** : dans un livre (HTML d'arXiv ou fichier TeX à chapitres), les onglets *Résumé*
  et *Relecture* ont un menu *Portée* (par défaut celui qu'on lit, ✓ pour ceux déjà faits), chaque chapitre avec son
  fil. L'assistant lit ce chapitre seul, avec le sommaire du livre et, des autres chapitres, les énoncés seuls (sans
  preuve) : ceux que le chapitre utilise, et ceux qui en dépendent, directement ou en chaîne. La relecture vérifie
  alors ces usages (*Uses from other chapters*) et dit quels énoncés suivants une erreur toucherait (*Impact on other
  chapters*). Les deux listes sont montrées, cliquables, avant l'envoi. L'onglet *Énoncés* montre lui aussi un
  chapitre à la fois (menu à la place du titre du chapitre : celui qu'on lit, suivi pendant la lecture, en
  HTML comme dans le PDF ; un chapitre choisi reste jusqu'au passage à un autre chapitre ; ou tout le livre) ; une
  recherche porte sur tout le livre. En lisant le
  PDF, un énoncé choisi dans le panneau s'ouvre à sa page même quand le HTML d'arXiv le numérote autrement que le PDF
  (*Proposition 7.10* d'un côté, *2.3.10* de l'autre).
- **Tout le livre, en parallèle** : la première entrée du menu *Portée*, *Tous les chapitres en parallèle, puis
  synthèse* (*Relecture*) ou *… puis résumé d'ensemble* (*Résumé*), relit ou résume chaque chapitre séparément, deux à
  la fois, puis écrit la synthèse du livre d'après ces relectures, ou un résumé d'ensemble court qui dégage la
  structure globale (pas chapitre par chapitre). Chaque relecture de chapitre se termine par une *fiche du chapitre*
  (notations et conventions, hypothèses générales, résultats d'autres chapitres utilisés et sous quelle forme,
  résultats fournis aux autres) ; la synthèse compare ces fiches pour trouver ce qu'aucune relecture isolée ne voit
  (notation ou hypothèse qui change, résultat utilisé avant d'être démontré ou sous une forme plus forte) et garde
  tous les points critiques et sérieux des chapitres. En *Relecture croisée*, chaque chapitre est relu par les deux
  assistants (4 demandes par chapitre). La tâche tourne dans l'application : on peut lire, poser d'autres questions ou
  fermer l'article pendant ce temps ; l'onglet montre la progression (chapitres faits, en cours, temps écoulé ; la
  durée totale est donnée à la fin), *Arrêter* garde les chapitres finis, et chaque chapitre fini s'ouvre déjà dans le menu. Un nouveau
  lancement reprend les chapitres déjà faits (relectures avec leur fiche), sauf si l'on coche *Relire aussi les
  chapitres déjà relus*.
- **Articles longs, section par section** : dans un article d'au moins deux sections, les onglets *Résumé* et
  *Relecture* ont un menu *Portée* : *Relecture complète de l'article* (par défaut, comme sans le menu), *Toutes les
  sections en parallèle, puis synthèse*, ou une section. Pour une section, l'assistant reçoit tout l'article, pour ses
  notations et définitions, mais ne traite que cette section, avec les énoncés qui lui sont liés, montrés avant l'envoi :
  ceux d'autres sections qu'elle utilise, ceux qui en dépendent, et ceux écrits ailleurs mais prouvés chez elle (ce
  qu'une preuve utilise compte dans la section où elle se trouve). L'option en parallèle fonctionne comme pour un livre.
  L'onglet *Graphe* offre le même choix : tout l'article par défaut, ou une section avec les énoncés d'autres sections
  qu'elle utilise directement.
- **Énoncés et preuves** : l'icône de note en marge (au survol) ouvre une note et, pour un énoncé,
  l'état de lecture *compris / à revoir / vérifié* (affiché dans le titre et la liste des énoncés).
- **Notes sans passage** : clic droit → « Ajouter une note », en HTML (sur le paragraphe ; dans un énoncé ou une
  preuve, sa note) ou dans le PDF (une icône dans la marge de la page, à cette hauteur) ; une note laissée vide disparaît.
- **Marque-pages** : clic droit → « Ajouter un marque-page » (ou ⌘D), avec un nom au choix. Un ruban rouge marque l'endroit dans la marge ; tous sont listés en tête de l'onglet Notes
  (un clic y ramène, en passant du HTML au PDF au besoin). Un marque-page posé sur une version arXiv antérieure est
  signalé (« posé sur la v1 ») ; l'ouvrir et l'enregistrer le confirme pour la version actuelle.
- **Renvois dans vos notes** : dans l'aperçu d'une note (onglet « Aperçu » de l'éditeur, cartes de l'onglet Notes),
  « Theorem 2.3 », « Lemme 4 », « (2.11) », « Section 3 », « [12] » deviennent des liens, comme dans les réponses de
  l'assistant : aperçu au survol dans le panneau, clic = aller à l'endroit. Le texte écrit n'est pas modifié.
- **Onglet Notes** du panneau : progression de lecture, fiche de lecture de l'article, puis les annotations en deux
  sections dépliables, « Dans le HTML (n) » dans l'ordre de l'article et « Dans le PDF (n) » par page, puis de haut en
  bas (passages surlignés, zones et notes épinglées ensemble) ; celle de la vue lue est ouverte, et suit la vue tant
  que vous n'avez pas vous-même déplié ou replié une section. Un clic y ramène, en changeant de vue au besoin. Un
  article lu dans une seule vue (PDF importé, fichier TeX de l'ordinateur, article arXiv sans version HTML) garde une
  seule liste.
- **Supprimer des notes** : chaque carte (passage surligné, zone, note libre, note d'énoncé) a une corbeille
  (« Supprimer cette note »). « Sélectionner » ajoute une case à chaque carte et une case « Tout » à chaque section ;
  la corbeille de la section supprime alors les cartes cochées (« Supprimer la sélection (n) »), et « Terminer »
  quitte le mode sélection. Chaque suppression affiche un message avec « Annuler », qui remet aussi les images des
  zones et les états de lecture ; des suppressions rapprochées partagent un seul « Annuler ». Les boutons
  « Supprimer » des fenêtres de note et de surlignage proposent aussi « Annuler ».
- Notes en Markdown (**gras**, *italique*, listes, citations) avec formules `$…$`, `$$…$$`,
  enregistrées automatiquement. Un article annoté n'est jamais effacé du cache.
- **Import** : Réglages > Lecture > « Importer des notes… » relit les fichiers exportés par arXivReader (un `.md` ou le
  `.zip`, qui liste aussi toute la bibliothèque et ses dossiers), sur cet ordinateur ou un autre : les articles et
  dossiers absents sont ajoutés, et une note déjà présente
  n'est remplacée que par une version plus récente. Le dossier d'export peut être changé (Réglages > Lecture > Dossier
  d'export), par exemple pour un dossier synchronisé par iCloud Drive ou Dropbox : l'archive y est alors écrite, en
  remplaçant la précédente. Chaque export est signé par l'ordinateur qui l'a fait : un fichier
  qui ne vient pas d'arXivReader, ou modifié depuis, est refusé ; un autre ordinateur est accepté une fois (son
  empreinte est dans ses réglages).
- **Export** : « Exporter les notes (Markdown) » en bas de l'onglet Notes (fiche de lecture, énoncés et preuves
  avec leur état, passages surlignés par section, formules en LaTeX), un .zip avec les images dans un dossier
  `images/` quand l'article a des zones encadrées du PDF ; Réglages > Lecture, « Exporter la bibliothèque et les
  notes (.zip) » : toutes les notes, un fichier par article, avec ces images, dans une archive .zip (dossier
  Téléchargements).
- **Notes entre ordinateurs** : les images des zones du PDF sont importées aussi, les suppressions sont transmises (la
  modification la plus récente gagne) et il n'y a qu'une ligne par énoncé, la version la plus récente l'emporte (l'application prévient avant de remplacer une note écrite sur cet ordinateur).

## Claude sur l'article (étape 4)

- **Connexion, une seule fois** : double-clic sur `Connecter Claude.command` (ou `./arxivreader login`).
  La page de connexion Claude s'ouvre dans le navigateur ; c'est votre abonnement Claude qui est utilisé,
  sans clé d'API (l'usage compte dans ses limites).
- **Énoncé** (onglet Dépendances, ou note en marge) : *Expliquer*. **Preuve** : *Détailler la preuve*
  (étapes numérotées, arguments ajoutés marqués **[added]**, points douteux **⚠**) et *Auditer la preuve*
  (verdict, problèmes avec leur gravité, hypothèses utilisées, dépendances ; le texte des énoncés et équations
  auxquels la preuve renvoie est joint, pour que l'assistant vérifie que chacun est appliqué dans ses hypothèses, même
  dans un long article envoyé en partie).
- **Passage** : le sélectionner, puis ✦ ; on peut ajouter une question.
- **Une conversation en trois fils** : *Questions* (questions sur l'article ; *↩ Répondre* sous une réponse pose
  une question de suite, rappelée au-dessus du champ et dans la question), *Résumé* et *Relecture* (le résumé
  structuré ou la relecture critique, lancés depuis la barre du bas, puis les questions posées dessus, dans le même
  onglet). Le plus ancien en haut, la saisie en bas ; Entrée envoie, Maj+Entrée va à la ligne. Boutons ↑ et ↓ en
  haut et en bas à droite : début ou fin du fil ; chaque onglet se rouvre là où on l'a laissé. *⋯* sous une
  réponse : copier l'échange, ou le supprimer (question et réponse ; un résumé ou une relecture part avec les
  questions posées dessus). *✎ Modifier*, au survol sous la dernière question envoyée : arrête la réponse si elle
  arrive encore et remet la question dans le champ (avec son passage ou sa zone du PDF) ; l'envoyer remplace
  l'échange, réponse comprise. **Mémoire** : chaque question part avec les échanges précédents de son fil (tout le
  fil *Questions*, ou le résumé, la relecture et les questions posées dessus), les plus récents d'abord si le fil est
  long (environ 50 000 caractères ; le document et l'échange auquel on répond toujours) : l'assistant s'appuie sur
  ce qu'il a déjà dit. Un résumé ou une relecture part sans mémoire. Le bouton ↗ en haut (*Envoyer à Claude*, ou à ChatGPT, à Gemini) ouvre une nouvelle
  conversation dans l'application ou le site de l'assistant, avec les références de l'article, et copie son texte
  complet dans le presse-papiers.
- **Relecture critique**, écrite comme le rapport d'un référé : d'abord un verdict (quels résultats principaux sont
  démontrés tels qu'écrits, lesquels non, ce qui tient malgré tout), puis les points à vérifier classés *Critique*,
  *Sérieux* et *Mineur*. Chaque point sérieux se suffit à lui-même : un titre court avec *certain* ou *soupçonné*, puis
  un ou deux paragraphes de prose (ce qui ne va pas et pourquoi, ce que cela touche, comment le réparer) ; les
  coquilles sont regroupées. Enfin, en une ou deux phrases, ce que l'assistant a suivi en détail ou seulement
  parcouru. Les erreurs sont toujours dites, et une réparation ne les retire jamais ; une preuve fausse n'est pas
  présentée comme un résultat faux. Une relecture simple peut manquer des erreurs : une relecture croisée en manque
  moins. Le **résumé** dit aussi la nouveauté revendiquée par les auteurs, puis les limites et questions ouvertes.
  Chaque point critique ou sérieux cite la ligne exacte concernée et, pour une étape jugée fausse ou douteuse, donne le
  plus petit cas à refaire à la main. Une rubrique *Results taken from the literature* liste chaque résultat extérieur dont
  dépendent les preuves, avec son renvoi tel qu'imprimé et un statut : *conforme à l'énoncé connu* (de mémoire, à
  confirmer), *semble mal cité* (pourquoi) ou *non vérifiable ici* (quoi vérifier).
- **Vérifier les points graves**, sous la dernière relecture (simple ou croisée) d'un article, d'une section ou d'un
  chapitre : le même assistant, avec un modèle au choix (plus léger par défaut), tente de réfuter chaque point critique ou
  sérieux d'après le texte, puis la relecture est réécrite ; les points sortent *Confirmé*, *Incertain* ou retirés (avec
  la raison). 2 demandes de plus, seulement quand on le décide ; la relecture vérifiée reste au-dessus. Une ligne de coût
  (« ≈ n demandes de la taille de l'article ») précède les lancements multiples.
- **Vérifier par le calcul** (énoncé, passage sélectionné, zone du PDF) : l'assistant écrit un script Sage ou SymPy qui
  teste la formule sur des cas particuliers ; bouton « Copier le code ». L'application n'exécute jamais rien.
- **Vos notes dans les questions** : votre note générale sur l'article (onglet Notes) accompagne chaque question,
  l'assistant peut s'y référer ; toutes vos notes et surlignages de la version lue l'accompagnent aussi quand la
  question en parle (« mes notes », « mes surlignages », « ma note générale »). Les résumés et relectures n'utilisent
  pas vos notes. Demandez « ajoute à ma note générale le lien avec mon travail sur … » : l'assistant propose un **Ajout
  à la note générale**, ajouté à la fin de la note sous son nom quand vous l'appliquez (Annuler remet la note).
- **Ce que l'assistant a lu** : bandeau « Lu : n % du texte seulement (pages … non envoyées) » quand l'article a été
  coupé, et « Réponse coupée par l'assistant » quand la réponse s'arrête sur une limite ; une relecture coupée n'est plus
  reprise comme complète. La réponse en cours est enregistrée toutes les quelques secondes.
- **Relecture croisée**, quand un deuxième assistant est prêt (Claude, Codex, Gemini ou un modèle local) :
  *Relecture simple* | *Relecture croisée* au-dessus du bouton de l'onglet *Relecture*, puis l'assistant, le modèle et le niveau
  de réflexion de chaque relecteur. Les deux assistants relisent l'article chacun de leur côté, le second compare
  les deux relectures, le premier répond à cette comparaison et rédige la synthèse : chaque point porte l'étiquette
  *Les deux*, le nom de l'assistant qui l'a seul relevé, *Désaccord* (les deux positions, et ce qui trancherait) ou
  *Retiré*. Les étapes précédentes restent repliées au-dessus. 4 demandes ; l'article part chez les deux
  assistants, sans son texte invisible. Une relecture faite, *Refaire* rouvre ce même choix (simple ou croisée,
  relecteurs), avec *Annuler* pour revenir aux questions.
- Réponses en direct, formules rendues, renvois (« Lemma 2.3 », « Theorems 1.2, 1.3 », « (2.11) ») cliquables ; *Ajouter à mes
  notes* les copie dans la note de l'énoncé ou de la preuve (sinon dans la fiche de lecture). Assistant (parmi
  ceux connectés), modèle (Opus, Fable, Sonnet, Haiku… selon votre abonnement) et niveau de réflexion au choix sous
  le champ de chaque sous-onglet de l'IA ; de même pour Codex et Gemini,
  d'après la liste de votre compte ou de votre clé. Les réponses sont conservées avec l'article.
- **Autres versions de l'article** : demandez ce qui a changé (« qu'est-ce qui a changé depuis la version 1 ? »,
  « quoi de neuf dans la dernière version ? ») ou posez une question sur une version nommée : le texte de cette
  version part avec la question (téléchargé d'abord au besoin), et la réponse indique où sont les changements
  (section, énoncé, équation, avec la numérotation de chaque version).
- Claude peut aussi annoter l'article, et traite vos notes de la même façon : il ne fait que **proposer**. Sa réponse
  se termine par « Annotations proposées (n) », chaque passage étant retrouvé dans l'article ; vous cochez ce que vous
  gardez, rien ne change avant *Appliquer la sélection (n)*, et *Annuler*, dans la confirmation, remet tout comme
  avant. Claude n'écrit jamais lui-même. Les annotations ne sont posées ou supprimées que sur la version lue.
  - **Annoter** : bouton *Annoter* sur un énoncé, ou toute demande du type « surligne… / annote… », aussi dans
    l'onglet *Relecture* pour marquer les points de la relecture. Claude propose des passages cités mot pour mot
    (couleur, note) et des notes sur un énoncé ou une preuve. Les nouvelles annotations sont marquées du nom de
    l'assistant. Une note qui a déjà un texte sur un énoncé ou une preuve n'est jamais réécrite : l'ajout de Claude va
    dessous, après un séparateur, signé « **Claude** — *non vérifié* ».
  - **Reporter des notes entre le HTML et le PDF** : « mets mes notes HTML sur le PDF », « exporte les notes html vers
    le pdf » (mettre, copier, déplacer, reporter, exporter, envoyer, appliquer, transcrire…, avec le HTML ou le PDF
    pour destination). Claude reçoit les annotations de l'article et propose leurs équivalents dans l'autre vue ; vos
    notes d'origine restent en place, et les notes d'énoncé, déjà dans les deux vues, ne sont pas recopiées. Un
    article lu en HTML charge son PDF en arrière-plan pour les y placer : le bouton affiche « Recherche dans le PDF… »
    tant qu'elles ne sont pas situées, et la confirmation indique combien n'ont pas pu être placées.
  - **Reprendre les notes d'une autre version** : « adapte mes notes de la v1 », « adapte les notes html de la v2 au
    pdf de la v5 ». Claude reconnaît chaque énoncé à son contenu plutôt qu'à son numéro, dit brièvement ce qui a
    changé pour ces notes, liste celles qu'il n'a pas retrouvées et propose les notes de la version lue. D'une
    version qui a des notes dans les deux vues, il reprend par défaut celles du HTML et propose de faire de même avec
    celles du PDF.
  - Dans les deux cas, dans un article à deux vues, chaque proposition dit où elle ira (« dans le HTML » / « dans le
    PDF »), et elle peut aussi être une *Zone* (rectangle tracé autour des lignes du passage cité dans le PDF, avec son
    image) ou une *Note épinglée* (dans la marge du PDF, ou sur un paragraphe du HTML ; une note libre déjà posée sur
    ce paragraphe n'est jamais réécrite, l'ajout va dessous). Vos notes que Claude garde telles quelles ou dont il ne
    change que les numéros restent les vôtres (sans signature, pas marquées comme celles de l'assistant) ; quand elles
    viennent d'une autre version, les notes écrites par un assistant sont réévaluées.
  - **Supprimer des notes** : « supprime mes surlignages jaunes de la section 3 », « enlève les notes de l'IA dans le
    PDF ». Claude reçoit la liste des annotations de l'article et propose celles à supprimer, montrées sous la forme
    « Supprimer · <nature> · <vue ou page> » avec le passage, l'image de la zone ou la note ; si la demande est
    ambiguë, il pose la question au lieu de deviner. Supprimer une note d'énoncé retire aussi son état de lecture.
- **Liens dans les réponses** : énoncés, équations, sections (« Section 3.2 », « §2.1 », « Appendix A ») et
  références (« [12] », « Smith and Jones (2007) ») cités par l'assistant sont des liens, avec le même aperçu au
  survol que dans l'article.
- **Réponses adaptées à vous** : chaque demande emporte votre profil (vos articles et le début de leur résumé,
  mots-clés, auteurs suivis, articles et livres de référence, catégories du feed) et ce que vous écrivez de vous
  dans *Réglages → Assistant IA → Votre profil* (domaine, niveau, ce qu'il faut détailler). Les réglages montrent
  exactement ce qui est envoyé. Le profil adapte le niveau et signale les vrais liens avec vos travaux ; il n'adoucit
  jamais une relecture.
- Claude ne reçoit que le texte de l'article (le texte invisible qu'il détecte est retiré : blanc, minuscule ou masqué ; quelques procédés échappent à la détection, voir MAINTENANCE), votre profil et la demande (et, si la
  demande en a besoin, le texte d'une autre version ou les annotations de l'article) : aucun
  outil, ni fichiers, ni réseau, ni commandes, ni réglages Claude Code personnels ; rien n'est gardé côté Claude Code.

### Autres assistants (Réglages → Assistant IA)

- **Assistant par défaut** : choisi parmi ceux qui sont prêts, et sélectionné à chaque lancement de l'application
  (sinon, le dernier choisi reste). Le menu sous le champ de l'onglet IA permet d'en changer à tout moment.
- **Comptes** : un assistant prêt, les réglages montrent le compte utilisé (Claude : adresse et abonnement), avec
  *Changer de compte…* (Claude, Codex : déconnexion puis reconnexion avec l'autre compte, dans le Terminal ; pour Claude,
la connexion passe par une fenêtre privée, ou le lien est copié pour y être collé, afin de ne pas reprendre la session du navigateur) et
  *Se déconnecter* ; pour Gemini, *Retirer la clé*, ou coller celle d'un autre compte Google. La connexion Claude est
  partagée avec Claude Code sur le même ordinateur. Un modèle local n'a pas de compte.

Pour un collègue sans abonnement Claude, l'onglet IA fonctionne aussi avec :

- **Codex** (OpenAI, compte ChatGPT) : `npm install -g @openai/codex`, puis `codex login`. Appelé par
  `codex exec` sans commandes ni recherche web, sans réglages personnels ni session enregistrée, dans un
  dossier vide, bac à sable en lecture seule.
- **Gemini** (Google) : par l'API Gemini, avec une clé créée sur [Google AI Studio](https://aistudio.google.com/apikey)
  et collée dans Réglages → Assistant IA ; le modèle se choisit parmi ceux que la clé permet. Une simple
  requête, sans aucun outil. Offre gratuite limitée (et, sur celle-ci, Google peut utiliser les échanges pour
  améliorer ses modèles), sinon payante à l'usage. Gemini CLI n'accepte plus les comptes Google gratuits
  depuis juin 2026.
- **Modèle local** (Ollama, LM Studio, llama.cpp… : tout serveur compatible OpenAI sur `127.0.0.1`) : rien ne
  quitte l'ordinateur. Prévoir un contexte d'au moins 32 000 jetons (`OLLAMA_CONTEXT_LENGTH=32768 ollama serve`) ;
  seul le début des longs articles (~70 000 caractères) est transmis. Les petits modèles sont nettement moins
  fiables en mathématiques.

Codex est un agent : ses outils sont coupés par ses propres réglages, une garantie moins forte que pour
Claude et Gemini (appelés sans aucun outil). Son intégration suit sa documentation (version d'octobre 2026)
mais n'a pas été essayée avec un vrai compte.

## Sécurité

- Serveur sur `127.0.0.1` seulement ; noms d'hôte étrangers et requêtes d'autres sites refusés. Chaque lancement
  tire au hasard un jeton de session que seule la fenêtre de l'application possède : aucun autre programme de
  l'ordinateur (autre compte, application confinée) n'atteint par lui votre bibliothèque, vos clés ou vos comptes IA.
- Clés d'API (Gemini, Semantic Scholar, Zotero) dans le trousseau de macOS (Windows : gestionnaire d'identifiants),
  pas dans la base ; celles enregistrées par une version précédente y passent au lancement suivant.
- HTML des articles nettoyé (scripts, formulaires, liens `javascript:` retirés) et politique CSP qui
  interdit tout script venant de l'article.
- Données (base SQLite + un dossier par article) dans `~/Library/Application Support/arXivReader` pour
  l'application, dans `library/` depuis le code source. Ailleurs, seulement ce que vous demandez : notes
  exportées (dossier Téléchargements) et, si vous activez la vérification hebdomadaire, son journal
  (`~/Library/Logs`) et sa tâche (`~/Library/LaunchAgents`).
- Connexions sortantes : arXiv (articles, nouveautés, nouvelles versions), OpenAlex (résumés et fiches d'articles par DOI, pour « Copier pour une IA » ; références d'un article récent, et articles citant un article que Semantic Scholar ne connaît pas, pour les papiers liés), doi.org (existence d'un DOI, même fonction), Semantic Scholar (recommandations,
  papiers liés, version arXiv d'une référence pour « Chercher sur arXiv »), zbMATH (recherche de citations, quand le
  lien zbMATH d'une référence est survolé ou atteint au clavier), GitHub (une fois par jour, numéro de la dernière
  version ; désactivable), l'assistant IA choisi, Zotero si une clé est donnée ; `./arxivreader check` appelle aussi
  chacun d'eux, sauf zbMATH et doi.org. Les liens DOI, MathSciNet et zbMATH s'ouvrent dans le navigateur, seulement au clic.
- **Copie quotidienne** de la base dans `backups/` (7 gardées, sans le cache des vecteurs) et contrôle d'intégrité au
  démarrage : une base réellement abîmée est mise de côté et la dernière copie saine remise, une base seulement occupée
  n'est jamais déplacée, et une base écrite par une version plus récente est refusée avec un message clair. Les réglages
  donnent la date de la dernière copie et le dossier.

## Maintenance

L'application dépend de services qu'elle ne contrôle pas (arXiv et ses pages LaTeXML, Semantic Scholar, OpenAlex,
doi.org, zbMATH, Zotero, les assistants IA, GitHub) et de WebKit, qui change avec macOS. Les tests (`tests/`) simulent ces services ;
`./arxivreader check` les appelle vraiment (sauf zbMATH et doi.org), une requête minimale chacun, et vérifie la forme des
réponses (✓ bon, ✗ changé ou en panne, – non vérifié : pas de clé, quota atteint). Elle signale aussi un changement de macOS ou de
WebKit depuis la fois précédente, avec les points à revoir à la main. Les assistants IA sont tous vérifiés, choisis
ou non : version du CLI de Claude et de Codex, connexion, modèles proposés par l'API Gemini ; une nouvelle version de
Codex ou un modèle Gemini retiré est signalé, avec les points à revoir (le CLI de Claude est celui du SDK, qui ne
change qu'avec arXivReader : son changement est seulement noté dans le rapport). `./arxivreader check --weekly` la lance
chaque lundi à 10 h par l'application installée (notification macOS en cas de problème ; journal dans
`~/Library/Logs/arXivReader-check.log`) ; `--no-weekly` l'arrête. Sans réseau à ce moment (Mac qui sort de veille),
elle réessaie trois fois en six minutes, puis le note sans notification. Un clic sur la notification, le menu Aide >
« Dernière vérification des services » ou le lien de Réglages > À propos ouvre le rapport entier, avec un
bouton pour le copier.

Versions : `requirements.txt` liste les paquets voulus, `requirements.lock` leurs versions exactes, testées, que
`.venv` installe et que l'application embarque ; `macos/build.sh` refuse de construire si `.venv` en diffère. Pour
mettre à jour un paquet, exprès et un à la fois : `.venv/bin/pip install -U <paquet>`, les tests, puis
`./arxivreader lock` (et committer). MathJax et pdf.js sont figés dans `static/vendor`.

Pour un assistant IA chargé de l'entretien : `MAINTENANCE.md` (règles, boucle de travail, publication, que faire
quand un service change, pièges connus), lu automatiquement par Claude Code (`CLAUDE.md`) et Codex (`AGENTS.md`).

## Organisation du code

```
app/            serveur Python (FastAPI)
  arxiv.py      identifiants, métadonnées (API arXiv, OAI-PMH quand elle refuse), téléchargement du HTML
  sanitize.py   nettoyage du HTML
  structure.py  sommaire, énoncés, preuves, dépendances, bibliographie
  texsource.py  lecture de la source TeX (options de classe, police, étiquettes de listes ; expansion avec l'origine de chaque ligne)
  feed.py       nouveautés arXiv (RSS, OAI-PMH), recommandations Semantic Scholar, repérage d'identifiants
  journals.py   revue où un article est paru (arXiv, Semantic Scholar)
  search.py     recherche dans tout arXiv (onglet Recherche) ; related.py : papiers liés (graphe), themes.py : leurs thèmes (grappes de liens), aithemes.py : thèmes par l'IA ; zotero.py : synchronisation avec Zotero ; check.py : vérification des services extérieurs ; onboarding.py : assistant de premier lancement ; export.py : export des notes ; notesync.py : export signé et import des notes d'un ordinateur à l'autre
  folders.py    dossiers de la bibliothèque ; fulltext.py : recherche dans le texte et les notes de la bibliothèque
  bibtex.py     BibTeX d'un article, construit hors ligne d'après ce qui est enregistré
  safety.py     version du schéma, contrôle d'intégrité au démarrage, copie quotidienne de la base (backups/)
  feedprune.py  élagage du cache du feed après 60 jours, vecteurs gardés en binaire
  profile.py    profil de recherche, pré-remplissage, auteurs suivis (homonymes) ; relevance.py : tri par pertinence
  annotations.py  surlignages, notes, état de lecture
  ai.py         texte de l'article et consignes pour Claude, appel sans outils (SDK Claude Agent) ; pages d'un
                scan en images, fenêtre autour de la question pour les livres longs
  bookjob.py    tous les chapitres d'un livre ou sections d'un article en parallèle, puis synthèse (tâche de fond)
  alerts.py     auteurs suivis et citations (vérification de fond, notifications) ; updates.py : nouvelles versions (GitHub)
  s2.py         Semantic Scholar (en-têtes, rythme des requêtes avec clé)
  keystore.py   clés d'API dans le trousseau du système ; config.py : chemins et réglages fixes ; version.py : numéro de version
  crossrefs.py  références qui sont des articles lus ici ; citations.py : articles qui citent les vôtres
  texstructure.py  structure tirée de la source TeX et pages du PDF (articles sans version HTML)
  providers.py  autres assistants : Codex (en ligne de commande), Gemini (API), modèle local (Ollama, LM Studio)
  localpdf.py   PDF importés de l'ordinateur (texte, titre, version arXiv) ; version arXiv et notice zbMATH
                d'une référence de la bibliographie
  texfile.py    fichiers TeX de l'ordinateur (compilation, bibliographie, vérifications, identifiants stables)
  texexport.py  copie annotée d'un projet TeX (notes en commentaires ou en marge, .zip)
  synctex.py    lecture du fichier SyncTeX (ligne de la source <-> page et position du PDF)
  latexml.py    version HTML expérimentale faite par LaTeXML (fichiers TeX, articles d'arXiv sans HTML)
  library.py    import d'un article, ses mises à jour et ses versions ; db.py : base SQLite ; main.py : routes web
macos/          application Mac : main.swift (fenêtre, onglets, serveur), icon.swift, build.sh, release.sh, build-beta.sh (copies d'essai,
                jamais installées dans /Applications)
windows/        application Windows : shell/ (fenêtre à onglets en C#, WebView2), launcher.py (serveur, construit
                par PyInstaller), smoke.ps1 (essai de l'application construite), build-requirements.txt
.github/        workflows : construction, tests et publication Windows (windows.yml), tests Linux (linux.yml)
static/         interface (HTML, CSS, JavaScript sans compilation) ;
                vendor/mathjax (MathJax 3.2.2), vendor/pdfjs (pdf.js 6.5.438, Apache 2.0)
                et fonts/ (Latin Modern) copiés localement
                menus de l'app Mac : commands.js (commandes de la barre de menus et leur état), trail.js (retour / avant),
                position.js (position de lecture), biblibrary.js (références vers la bibliothèque), bibtex.js (copie et export)
tests/          tests hors ligne : .venv/bin/python -m unittest discover tests
```

## Inspiration

arXivReader s'inspire en partie d'[arXivpecker](https://github.com/MingchenXia/arXivpecker) de Mingchen Xia,
un lecteur d'articles de mathématiques local et assisté par IA. Les deux projets ne partagent pas de code :
arXivReader a été écrit indépendamment (Python, HTML LaTeXML d'arXiv et MathJax), avec ses propres choix —
rendu de l'HTML officiel, feed quotidien trié selon votre profil, assistant IA sans outils ni réseau,
application Mac installable.

## Licence

MIT, © 2026 [seldon39](https://github.com/seldon39). Le texte de la licence est joint aux applications Mac et Windows ;
Réglages → À propos le rappelle.
