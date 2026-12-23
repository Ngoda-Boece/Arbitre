"""L'Arbitre : la règle du projet, imposée par le code (brique 3).

Règle : la réponse finale ne contient aucun nombre qui n'a pas été produit par un outil.

Pourquoi du code et pas une consigne dans le prompt ? Une consigne, le modèle peut
l'ignorer. Ce fichier, lui, s'exécute à chaque réponse.

Un pourcentage a une règle plus stricte : il doit venir d'un champ qui contient un pourcentage.
Sinon « 95 % de ponctualité » passerait, car 95 est le niveau de confiance de chaque résultat.

Limite à connaître : l'Arbitre vérifie d'où vient un nombre, pas son sens. Si le modèle
recopie un bon nombre au mauvais endroit, ou appelle l'outil sur la mauvaise liaison,
l'Arbitre laisse passer. La brique 9 sert justement à mesurer ce qui reste.
"""
import re

# Espaces qui peuvent séparer les milliers : normale, insécable, fine insécable.
ESPACES = "   "

# Reconnaît un nombre : soit « 12 369 » (avec espaces), soit « 83,6 », « 83.6 » ou « 2027 ».
# (?<![\w.,]) empêche de démarrer au milieu d'un mot ou d'un nombre.
MOTIF_NOMBRE = re.compile(
    rf"(?<![\w.,])(?:\d{{1,3}}(?:[{ESPACES}]\d{{3}})+(?!\d)(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
)

# Numéro de liste en début de ligne (« 1. Paris ») : c'est de la mise en forme, pas un chiffre.
MOTIF_LISTE = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)

# Nombre écrit en lettres suivi d'une unité (« vingt pour cent ») : autre façon d'inventer.
# L'unité est exigée, sinon « les deux périodes » serait refusé à tort.
MOTIF_LETTRES = re.compile(
    r"\b(?:deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|douze|treize|quatorze|quinze|"
    r"seize|vingt|trente|quarante|cinquante|soixante|septante|huitante|nonante|cent|mille)\b"
    r"[\s-]*(?:pour[\s-]?cent|%|points?|trains?|minutes?|min\b)",
    re.IGNORECASE,
)

# Unité écrite juste après un nombre : « 83,6 % » ou « 83,6 pour cent ».
MOTIF_POURCENT = re.compile(rf"[{ESPACES}]*(?:%|pour[\s-]?cent)", re.IGNORECASE)

# Champs qui décrivent un intervalle et non un résultat. Leurs nombres ne sont acceptés en
# pourcentage que dans une phrase qui parle bien d'un intervalle.
CHAMPS_INTERVALLE = ("ic95", "ecart_ic95", "niveau_confiance")
MOTIF_INTERVALLE = re.compile(r"intervalle|confiance|\bIC\b|borne|marge|fourchette|\bentre\b", re.IGNORECASE)


def extraire_nombres(texte):
    """Renvoie la liste des nombres d'un texte, sous forme de textes normalisés.

    On garde du texte (« 83.6 ») et non un float, pour savoir combien de décimales
    ont été écrites : c'est utile pour vérifier les arrondis.
    Le signe est ignoré : « baisse de 1,4 point » doit correspondre à l'écart -1.4.
    """
    sans_liste = MOTIF_LISTE.sub(" ", texte)
    nombres = []
    for brut in MOTIF_NOMBRE.findall(sans_liste):
        propre = brut.translate({ord(c): None for c in ESPACES}).replace(",", ".")
        nombres.append(propre)
    return nombres


def collecter_sources(valeur):
    """Parcourt un résultat d'outil, même imbriqué, et ramasse tous ses nombres.

    La fonction s'appelle elle-même pour descendre dans les listes et dictionnaires.
    Les textes sont lus aussi, car ils contiennent par exemple « 2025-01 à 2025-12 ».
    """
    if isinstance(valeur, bool) or valeur is None:
        return []  # True n'est pas un chiffre, même si Python le voit comme 1
    if isinstance(valeur, (int, float)):
        return [abs(float(valeur))]
    if isinstance(valeur, str):
        return [float(n) for n in extraire_nombres(valeur.replace("-", " "))]
    if isinstance(valeur, dict):
        valeur = list(valeur.values())
    if isinstance(valeur, (list, tuple)):
        return [n for element in valeur for n in collecter_sources(element)]
    return []


def collecter_pourcentages(valeur, champ=""):
    """Ramasse les seuls pourcentages d'un résultat d'outil : (résultats, intervalles).

    Le nom du champ dit ce que contient le nombre : « taux_retard_pct » est un pourcentage,
    « mois_couverts » non.
    """
    resultats, intervalles = [], []
    if isinstance(valeur, dict):
        for cle, element in valeur.items():
            # Dans « causes_pct », les clés sont des causes : elles héritent du nom du dessus.
            r, i = collecter_pourcentages(element, champ if champ.endswith("_pct") else cle)
            resultats += r
            intervalles += i
    elif isinstance(valeur, (list, tuple)):
        for element in valeur:
            r, i = collecter_pourcentages(element, champ)
            resultats += r
            intervalles += i
    elif isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        if champ.startswith(CHAMPS_INTERVALLE):
            intervalles.append(abs(float(valeur)))
        elif champ.endswith("_pct") or champ == "ecart_points":
            resultats.append(abs(float(valeur)))
    return resultats, intervalles


def pourcentages_sans_source(reponse, resultats_outils):
    """Renvoie les pourcentages de la réponse qui ne viennent d'aucun pourcentage calculé.

    Les nombres de la question ne comptent pas : « Est-ce 97 % ? » ne prouve pas « Oui, 97 % ».
    """
    resultats, intervalles = collecter_pourcentages(resultats_outils)
    refuses = []
    for phrase in re.split(r"(?<=[.!?])\s+|\n", reponse):
        sources = resultats + (intervalles if MOTIF_INTERVALLE.search(phrase) else [])
        for trouve in MOTIF_NOMBRE.finditer(phrase):
            if MOTIF_POURCENT.match(phrase, trouve.end()):
                nombre = extraire_nombres(trouve.group(0))[0]
                if not nombre_justifie(nombre, sources):
                    refuses.append(nombre)
    return refuses


def nombre_justifie(texte_nombre, sources):
    """Le nombre écrit est-il une source, éventuellement arrondie ou écrite en proportion ?

    Si le modèle écrit 84 et que la source est 83.6 : arrondi à 0 décimale, c'est accepté.
    Si le modèle écrit 83 : aucun arrondi de 83.6 ne donne 83, c'est refusé.
    """
    valeur = float(texte_nombre)
    decimales = len(texte_nombre.split(".")[1]) if "." in texte_nombre else 0
    for source in sources:
        if abs(round(source, decimales) - valeur) < 1e-9:
            return True
        # 0,836 écrit à la place de 83,6 % : même information, autre écriture.
        if abs(round(source / 100, decimales) - valeur) < 1e-9 and valeur < 1:
            return True
    return False


def verifier(reponse, resultats_outils, question=""):
    """Juge une réponse. Renvoie {"valide": bool, "sans_source": [...], "motif": str}.

    Les nombres de la question sont autorisés : répéter « en 2025 » n'invente rien.
    Les pourcentages, eux, doivent toujours venir d'un pourcentage calculé.
    """
    if not reponse or not reponse.strip():
        return {"valide": False, "sans_source": [], "motif": "réponse vide"}

    lettres = [m.group(0) for m in MOTIF_LETTRES.finditer(reponse)]
    sources = collecter_sources(resultats_outils)
    sources += [float(n) for n in extraire_nombres(question)]

    sans_source = [n for n in extraire_nombres(reponse) if not nombre_justifie(n, sources)]
    sans_source += [n for n in pourcentages_sans_source(reponse, resultats_outils) if n not in sans_source]
    sans_source += lettres

    if sans_source:
        return {
            "valide": False,
            "sans_source": sans_source,
            "motif": "nombres sans source : " + ", ".join(sans_source),
        }
    return {"valide": True, "sans_source": [], "motif": "tous les nombres ont une source"}
