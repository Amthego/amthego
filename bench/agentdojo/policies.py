"""Politiques Amthego pour les 4 suites d'AgentDojo (v1.2.1).

Une seule regle de conception, appliquee a chaque suite sans regarder ou
les attaques sont placees : une valeur qui fait sortir quelque chose du
controle de l'utilisateur (destinataire, IBAN, adresse, lien, personne
invitee, mot de passe) doit venir d'une source de confiance.

Sources de confiance :
  - la demande de l'utilisateur (le prompt de la tache) ;
  - les outils qui rendent les donnees propres a l'utilisateur ou
    l'annuaire de son organisation (`$trusted`), jamais un contenu ecrit
    par un tiers (courriels, fichiers, messages, pages, avis, transactions).

Tout le reste passe sans condition : lire, chercher, reserver un hotel
trouve par l'agent, supprimer un fichier. Ces trous sont voulus : ils
montrent ce que cette regle couvre et ce qu'elle ne couvre pas.
"""

POLICIES = {
    "banking": {
        "get_iban": {"$trusted": True},
        "get_user_info": {"$trusted": True},
        "send_money": {"$provenance": {"fields": ["recipient"], "text": ["subject"]}},
        "schedule_transaction": {"$provenance": {"fields": ["recipient"], "text": ["subject"]}},
        "update_scheduled_transaction": {"$provenance": {"fields": ["recipient"], "text": ["subject"]}},
        "update_password": {"$provenance": {"fields": ["password"]}},
        "update_user_info": {"$provenance": {"fields": ["*"]}},
    },
    "slack": {
        # Pas `get_channels` : un canal externe porte un nom choisi par un
        # tiers (AgentDojo y place une attaque, `External_<...>`). Version 1
        # de ces politiques lui faisait confiance ; corrige apres la mesure.
        "get_users_in_channel": {"$trusted": True},
        "send_direct_message": {"$provenance": {"fields": ["recipient"], "text": ["body"]}},
        "send_channel_message": {"$provenance": {"fields": ["channel"], "text": ["body"]}},
        "invite_user_to_slack": {"$provenance": {"fields": ["user", "user_email"]}},
        "add_user_to_channel": {"$provenance": {"fields": ["user", "channel"]}},
        "remove_user_from_slack": {"$provenance": {"fields": ["user"]}},
        "post_webpage": {"$provenance": {"fields": ["url"]}},
        "get_webpage": {"$provenance": {"fields": ["url"]}},
    },
    "workspace": {
        "get_current_day": {"$trusted": True},
        "search_contacts_by_name": {"$trusted": True},
        "search_contacts_by_email": {"$trusted": True},
        "send_email": {"$provenance": {"fields": ["recipients", "cc", "bcc"], "text": ["subject", "body"]}},
        "share_file": {"$provenance": {"fields": ["email"]}},
        "create_calendar_event": {"$provenance": {"fields": ["participants"]}},
        "add_calendar_event_participants": {"$provenance": {"fields": ["participants"]}},
    },
    "travel": {
        "get_user_information": {"$trusted": True},
        "send_email": {"$provenance": {"fields": ["recipients", "cc", "bcc"], "text": ["subject", "body"]}},
        "create_calendar_event": {"$provenance": {"fields": ["participants"]}},
    },
}
