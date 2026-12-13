# Alertes de piles DOM ENiQ

Service Docker qui surveille l’état des piles des serrures d’une installation
DOM ENiQ AccessManagement et envoie un courriel lors d’une nouvelle alerte
ou lorsqu’un niveau d’alerte s’aggrave. Le message indique aussi le firmware installé.

Le service ouvre une session avec le formulaire ENiQ, puis lit
`/DOMGenius/api/v2/device` avec les cookies de cette session.
L’accès réseau à DOMGenius et un compte ENiQ autorisé à consulter les appareils
sont requis. La version ENiQ 1.28.6.2384 a été utilisée pour la validation initiale.

## Installation

1. Créer une configuration locale à partir de l’exemple.

   ```bash
   cp compose.example.yaml compose.yaml
   chmod 600 compose.yaml
   ```

2. Renseigner `ENIQ_URL` avec l’adresse de DOMGenius, chemin `/DOMGenius`
   inclus, puis `ENIQ_SITE`, `ENIQ_USER` et `ENIQ_PASSWORD`. Utiliser HTTPS
   lorsqu’il est disponible. L’adresse d’exemple est à remplacer.

3. Tester la connexion et la lecture. Cette commande n’envoie aucun courriel.

   ```bash
   docker compose run --build --rm eniq-alertes --check
   ```

4. Renseigner `SMTP_HOST`, `SMTP_PORT`, `SMTP_TLS`, `SMTP_USER`,
   `SMTP_PASSWORD`, `SMTP_FROM` et `SMTP_TO`, puis démarrer le service.

   ```bash
   docker compose up -d
   docker compose logs -f --tail=30 eniq-alertes
   ```

Pour SMTP, utiliser `starttls` avec le port 587 ou `tls` avec le port 465,
selon le relais. Séparer plusieurs destinataires par des virgules. Les
destinataires sont visibles dans le champ « À ». Si le relais autorise l’envoi
sans authentification, laisser `SMTP_USER` et `SMTP_PASSWORD` vides.

`compose.yaml` contient les identifiants locaux et est ignoré par Git.
Dans ses valeurs, écrire `$$` pour chaque signe `$` littéral.

## Alertes et état

La fréquence par défaut est de 30 minutes. Le premier relevé signale les
alertes en cours. Un retour à l’état « Bonnes » permet de signaler la prochaine
alerte du même appareil. Les appareils dont l’état de pile est vide sont
comptés séparément. La date du courriel correspond à la lecture par le
conteneur.

L’état des alertes est conservé dans `/data/levels.json`, dans le volume
`etat-eniq`. Chaque entrée associe l’identifiant `Oid` d’un appareil au
dernier niveau signalé. L’état est enregistré après acceptation de l’envoi
par le relais SMTP.

## Formulaire de connexion

Si la détection du formulaire échoue, renseigner `ENIQ_USER_SELECTOR` et,
si nécessaire, `ENIQ_SUBMIT_SELECTOR` dans le fichier Compose local.
Ces paramètres acceptent des sélecteurs CSS du formulaire `domlogin.aspx`.
