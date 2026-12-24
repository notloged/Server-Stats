# Server Stats — Widget Bureau Windows (SSH)

Un widget léger, sans bordure et semi-transparent qui affiche en temps réel sur votre bureau Windows les métriques d'un serveur Linux distant **via SSH (sans rien installer sur le serveur)**.

## Données affichées

- **CPU** : pourcentage d'utilisation, charge moyenne (`1m / 5m / 15m`), mini-graphique historique
- **Mémoire** : RAM utilisée / totale (Go), pourcentage, et Swap si actif
- **GPU / VRAM** : taux d'utilisation GPU (%) et mémoire vidéo utilisée / totale avec barres dédiées (détection automatique NVIDIA via `nvidia-smi` et AMD via sysfs, multi-GPU supporté, masqué automatiquement si aucun GPU n'est présent)
- **Disque dur** : espace utilisé / total et pourcentage sur `/` (et tout autre point de montage configuré, ex. `/mnt/data`)
- **Réseau** : débits download (`↓`) et upload (`↑`) en temps réel, interface détectée automatiquement (ou fixée), mini-graphique double courbe
- **Statut** : indicateur vert/orange/rouge, nom d'hôte et uptime du serveur

## Démarrage rapide

### 1. Lancer immédiatement (zéro installation)

Le widget utilise `tkinter` (inclus avec Python) et **OpenSSH Windows (`ssh.exe`)** pour les clés SSH.

- **Double-clic sur `start_widget.vbs`** → lance le widget silencieusement sur le bureau (sans fenêtre noire).
- Ou via `start_widget.bat` / `python main.py` pour voir d'éventuels messages.
- Au premier lancement (tant qu'aucun serveur n'est configuré), il démarre en **mode démo** pour vous montrer le rendu.

> Vous pouvez aussi forcer le mode démo avec :
> ```powershell
> python main.py --demo
> ```

### 2. Configurer votre serveur

Faites **clic droit → Paramètres...** (ou cliquez sur `⚙` en haut à droite du widget) :

- **Hôte / IP** : ex. `192.168.1.50`
- **Port SSH** : `22` (par défaut)
- **Utilisateur** : votre utilisateur SSH
- **Authentification** :
  - **Clé SSH** *(recommandé)* : fonctionne directement avec OpenSSH Windows ou `paramiko`. Laissez le chemin vide pour utiliser la clé par défaut (`~/.ssh/id_ed25519` / `id_rsa` / `ssh-agent`).
  - **Mot de passe** : nécessite `paramiko` (`pip install -r requirements.txt`). Le mot de passe n'est enregistré dans `config.json` que si vous cochez la case dédiée.
- **Disques** : points de montage séparés par des virgules (ex. `/, /mnt/data`).
- **Interface réseau** : `auto` (sélectionne automatiquement l'interface la plus active) ou un nom précis (`eth0`, `ens18`, `enp3s0`…).
- Décochez **Mode démo**, cliquez sur **Tester la connexion**, puis **Enregistrer**.

## Optionnel : installer `paramiko`

Recommandé si vous voulez une connexion SSH persistante plus rapide ou l'authentification par mot de passe :

```powershell
pip install -r requirements.txt
```

## Contrôles du widget

- **Glisser-déposer** : déplacez le widget depuis l'en-tête ou le fond ; sa position est mémorisée automatiquement.
- **`📌`** : activer/désactiver « Toujours au premier plan ».
- **`◐`** : faire varier l'opacité (`95% → 85% → 72% → 58%`).
- **`↻`** : forcer un rafraîchissement immédiat.
- **`⚙`** : ouvrir les paramètres.
- **Clic droit** : menu contextuel (mode compact, afficher/masquer les mini-graphiques, réinitialiser la position, quitter).

## Lancement automatique avec Windows

1. Appuyez sur `Win + R`, tapez `shell:startup`, validez.
2. Créez un raccourci vers `start_widget.vbs` dans ce dossier.
