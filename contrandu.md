# Compte rendu de test

## 1. Questions

### 1.1 Pourquoi le fond est-il transparent et pas blanc ?

Arguments pour un fond blanc :

- Plus besoin de poser des pixels pour remplir une zone blanche.
- Le transparent oblige à utiliser un objet pour qu'une case redevienne vide.
  Si on rate un clic et qu'on corrige avec du blanc, ça se voit : ça fait un raté.
- On ne voit pas qu'un outil a été utilisé sur un dessin, ce qui empêche toute négociation.

### 1.2 Pourquoi les pourcentages de rareté sont-ils incohérents ?

Constat : certains objets communs ont 2,7 % de chance et d'autres 12,7 %.
La rareté ne veut donc rien dire : dans certaines box, un objet rare a autant de chance qu'un mythique.

Proposition : fixer un pourcentage par rareté, puis répartir à l'intérieur de chaque catégorie.

- Commun : 50 %
- Rare : 30 %
- Épique : 15 %
- Légendaire : 4 %
- Mythique : 1 %
  Exemple dans une catégorie : légendaires = 70 % pour un objet, 30 % pour l'autre.

## 2. Bugs (ou impression de bug)

- Les boutons dépassent un peu de la zone de jeu (l'ombre des emplacements de tourelle, en bas).
- Les emplacements de tourelle ne sont pas affectés par le camera shake : ils restent immobiles.
- Les loot box ont un pixel manquant en bas à droite dans l'étoile.
- Le bouton « Utilisez vos outils sur une grille » ne déplie pas le menu. Ce serait bien qu'il le fasse.
- Petites incohérences d'interface entre écrans, par exemple l'icône de crédit
  diffère entre la boutique et la page Tower Defense.

### Texte « Bugs vaincus aujourd'hui »

Texte actuel : « Bugs vaincus aujourd'hui : 200 / 200 bits, plafond du jour atteint, reprise à minuit. »
Problème : le compteur n'augmente pas quand un bug est tué, donc le texte n'est pas logique.
On a l'impression qu'il augmente quand on en tue un. L'utilisateur a besoin de plus d'informations.
Proposition : ajouter un tooltip sur le compteur qui explique ce qui le fait monter.

## 3. Améliorations

### 3.1 Mini-carte en haut à droite

Utile, mais gênante si on veut placer son dessin dans cette zone :
quand l'écran se dézoome, elle cache à moitié les dessins, donc ces pixels ont moins de valeur.
Solutions :

- pouvoir la cacher ;
- ou ne l'afficher que quand la souris est sur la zone de dessin.
  Même chose pour tous les boutons qui sont sur le canvas.

### 3.2 Page des mises à jour

Ajouter un bouton pour revenir à l'accueil.
Aujourd'hui il faut descendre tout en bas pour y retourner. Avec 80 versions, il faudrait scroller des heures.

### 3.3 Tower Defense : placement des tourelles

Beaucoup de tourelles ne sont pas très utiles actuellement :
mettre celle avec le plus de DPS est souvent le plus rentable.
Le problème : on n'a pas vraiment le choix de l'emplacement des tourelles.
Propositions :

- pouvoir les placer où on veut ;
- ou, au lieu d'acheter un terrain, acheter un emplacement supplémentaire,
  et pouvoir déplacer les tourelles entre les différents emplacements.
- pouvoir revendre une tourelle à 70-80 % de son prix pour changer de stratégie.

### 3.4 Tower Defense : vagues tentées

Je ne vois pas l'intérêt des vagues tentées : ce sera toujours juste 1 de plus que le jalon. ( dans Progression)

### 3.5 Coffres (avis personnel)

Je n'aime pas les ronds de couleur autour des coffres ni les shadowbox autour.
Il vaudrait mieux des skins différents, ou alors une ombre qui part du bas de la carte et qui monte.

## 4. Nouvelles idées

- Afficher la version en petit, en haut à droite dans le header.
