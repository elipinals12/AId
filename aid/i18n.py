"""Languages: one setting drives the screen text, speech-to-text, the AI's reply language and the voice.

Each step uses the best route for the chosen language:
- AI: answers directly in languages it is strong in (NATIVE). Any other language: the question is
  translated to English, the AI answers in English, and the answer is translated back (NLLB-200).
- Speech in: Whisper, set to the language (99 languages). Others: typing only.
- Voice: Kokoro (KOKORO) -> Piper -> the computer's own voice.
- Screen text: written by hand for es/fr; for others machine-translated once and saved.
"""
import json
import locale
import os
import platform
import re
import string
import subprocess
from dataclasses import dataclass
from typing import Optional

from .languages import ROWS


@dataclass(frozen=True)
class Lang:
    code: str
    nllb: Optional[str]      # translator code, None = not covered
    whisper: Optional[str]   # speech-to-text code, None = typing only
    english: str             # name for the AI / search
    own: str                 # name in its own language
    piper: Optional[str]     # Piper voice file


LANGS = {r[0]: Lang(*r) for r in ROWS}
MAIN = ["en", "es", "fr"]  # quick buttons on the first screen
KOKORO = {"en": ("af_heart", "en-us"), "es": ("ef_dora", "es"), "fr": ("ff_siwis", "fr-fr"),
          "it": ("if_sara", "it"), "pt": ("pf_dora", "pt-br"),
          "zh": ("zf_xiaobei", "cmn"), "zh-Hant": ("zf_xiaobei", "cmn")}  # zh: clearer than the Piper voice
# Qwen2.5 names these as well supported; everything else goes through the translator
NATIVE = {"en", "es", "fr", "pt", "de", "it", "ru", "zh", "zh-Hant", "ja", "ko", "vi", "th", "ar", "id", "nl", "tr"}

_cur = "en"
_machine: dict = {}  # machine-translated screen text for the current language


def lang() -> str:
    return _cur


def cur() -> Lang:
    return LANGS[_cur]


def set_lang(code: str) -> None:
    global _cur, _machine
    _cur = code if code in LANGS else "en"
    _machine = {}
    if _cur not in STRINGS and _cur != "en":
        try:
            _machine = json.loads(_ui_cache().read_text(encoding="utf-8"))
        except Exception:
            pass


_SCRIPTS = [(r"[\u3040-\u30ff]", "ja"), (r"[\uac00-\ud7af]", "ko"), (r"[\u4e00-\u9fff]", "zh"),
            (r"[\u0600-\u06ff]", "ar"), (r"[\u0400-\u04ff]", "ru"), (r"[\u0900-\u097f]", "hi"),
            (r"[\u0e00-\u0e7f]", "th"), (r"[\u0b80-\u0bff]", "ta"), (r"[\u0980-\u09ff]", "bn"),
            (r"[\u0370-\u03ff]", "el"), (r"[\u0590-\u05ff]", "he")]
_STOP = {"en": "the is are you what how do i my can please it this to and of in",
         "es": "el la los las es son que qué cómo por para una un yo mi puedes de en y está hola gracias",
         "fr": "le la les est sont que quoi comment pour une un je mon peux de et vous bonjour merci",
         "de": "der die das ist sind was wie für eine ein ich mein kannst und nicht hallo danke",
         "pt": "o a os as é são que como para uma um eu meu pode de em e você olá obrigado",
         "it": "il lo la gli è sono che come per una un io mio puoi di e ciao grazie"}
_STOP = {k: set(v.split()) for k, v in _STOP.items()}


def from_whisper(code: str) -> Optional[str]:
    """Whisper language code -> ours (the chosen language wins when they share one)."""
    if cur().whisper == code:
        return _cur
    if code in LANGS and LANGS[code].whisper == code:
        return code
    return next((k for k, L in LANGS.items() if L.whisper == code), None)


def guess(text: str) -> Optional[str]:
    """Rough language of a typed message: by script, or by common words for Latin-script languages.
    None = can't tell (keep the chosen language)."""
    letters = re.findall(r"[^\W\d_]", text)
    if not letters:
        return None
    for pat, code in _SCRIPTS:
        if len(re.findall(pat, text)) >= len(letters) * 0.3:
            if code in ("zh", "ru", "ar") and LANGS[_cur].nllb and LANGS[_cur].nllb[-4:] == LANGS[code].nllb[-4:]:
                return _cur  # same script as the chosen language (e.g. Ukrainian vs Russian): keep it
            if code == "ru" and re.search(r"[іїєґІЇЄҐ]", text):
                return "uk"
            return code
    words = re.findall(r"[^\W\d_]+", text.lower())
    if len(words) < 3:
        return None
    score = {k: sum(w in v for w in words) for k, v in _STOP.items()}
    best = max(score, key=score.get)
    if score[best] >= 2 and score[best] > 2 * sorted(score.values())[-2]:
        return best
    return None


def native(code: str = None) -> bool:
    """True = the AI handles this language itself (or no translator covers it, so it must try)."""
    code = code or _cur
    return code in NATIVE or not LANGS[code].nllb


def name(code: str = None) -> str:
    return LANGS[code or _cur].own


def english_name(code: str = None) -> str:
    return LANGS[code or _cur].english


def system_lang() -> str:
    """Language of the computer, for the first launch."""
    tags = [os.environ.get(k, "") for k in ("LC_ALL", "LC_MESSAGES", "LANG")]
    try:
        if platform.system() == "Windows":
            import ctypes

            tags.insert(0, locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), ""))
        elif platform.system() == "Darwin":
            out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                                 text=True, timeout=2).stdout
            tags[:0] = re.findall(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*", out)[:1]
        tags.append(locale.getlocale()[0] or "")
    except Exception:
        pass
    for tag in tags:
        tag = tag.split(".")[0].replace("_", "-").lower()
        if tag.startswith("zh") and any(x in tag for x in ("hant", "tw", "hk", "mo")):
            return "zh-Hant"
        base = tag.split("-")[0]
        if base in LANGS:
            return base
    return "en"


def t(text: str, **kw) -> str:
    s = STRINGS.get(_cur, {}).get(text) or _machine.get(text) or text
    return s.format(**kw) if kw else s


# ----- machine-translated screen text -----
def _ui_cache():
    from .paths import config_dir

    return config_dir() / f"ui-{_cur}.json"


def ui_ready() -> bool:
    return _cur == "en" or _cur in STRINGS or bool(_machine) or not cur().nllb


def _fields(s: str) -> list:
    return sorted(f for _, f, _, _ in string.Formatter().parse(s) if f)


def translate_ui(translator) -> None:
    """Translate every screen string into the current language once, keep it on disk.
    A string whose {placeholders} got mangled stays English."""
    global _machine
    keys = list(STRINGS["es"])
    out = {}
    for k, v in zip(keys, translator.many(keys, "eng_Latn", cur().nllb)):
        try:
            if v.strip() and _fields(v) == _fields(k):  # _fields raises on broken braces
                out[k] = v
        except Exception:
            pass
    _machine = out
    try:
        _ui_cache().write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


STRINGS = {
    "es": {
        "Hi! I'm AId.\nType a question below, or press Talk and say it.\nPress \"Show my screen\" and I can see what you see.":
            "¡Hola! Soy AId.\nEscribe una pregunta abajo, o pulsa Hablar y dila.\nPulsa \"Mostrar mi pantalla\" y podré ver lo que ves.",
        "Settings": "Ajustes",
        "New chat": "Nueva charla",
        "Chats": "Charlas",
        "Back": "Volver",
        "Starting...": "Iniciando...",
        "Stop": "Parar",
        "Working out what to search...": "Pensando qué buscar...",
        "You": "Tú",
        "Check your words, then press Send.": "Revisa tus palabras y pulsa Enviar.",
        "Copied the whole chat. Paste it with Ctrl+V.": "Copiado todo el chat. Pégalo con Ctrl+V.",
        "Code": "Código",
        "Let me look at your screen. This takes a moment.": "Voy a mirar tu pantalla. Tarda un momento.",
        "Let me look that up.": "Déjame buscarlo.",
        "Reading what I found...": "Leyendo lo que encontré...",
        "Double-checking the answer...": "Revisando la respuesta...",
        "Double-check answers before reading them out (a little slower)": "Revisar las respuestas antes de leerlas en voz alta (un poco más lento)",
        "Copy": "Copiar",
        "Copied!": "¡Copiado!",
        "Interrupt": "Interrumpir",
        "Sources:": "Fuentes:",
        "Talk": "Hablar",
        "Done talking": "Ya terminé",
        "Stop listening": "Dejar de escuchar",
        "Should I do it? Say yes or no.": "¿Lo hago? Di sí o no.",
        "Say or press Yes to let me. I will not ask again.": "Di o pulsa Sí para permitirlo. No volveré a preguntar.",
        "May I look at your screen? Say or press Yes. I will not ask again.": "¿Puedo mirar tu pantalla? Di o pulsa Sí. No volveré a preguntar.",
        "Okay, I won't look.": "De acuerdo, no miraré.",
        "Ask before looking at my screen": "Preguntar antes de mirar mi pantalla",
        "Ask before pressing keys or typing": "Preguntar antes de pulsar teclas o escribir",
        "Talk is off. Press Talk to speak, or type.": "Hablar está apagado. Pulsa Hablar para hablar, o escribe.",
        "Hands-free: listen again after every answer": "Manos libres: escuchar después de cada respuesta",
        "Done talking ({n})": "Ya terminé ({n})",
        "Show my screen": "Mostrar mi pantalla",
        "Send": "Enviar",
        "Screen added. Now ask about it.": "Pantalla añadida. Ahora pregunta.",
        "Remove": "Quitar",
        "Getting ready...": "Preparando...",
        "Couldn't start ({e}). Check internet and disk space, then click here.":
            "No pude iniciar ({e}). Revisa internet y el espacio en disco, y haz clic aquí.",
        "Switching to a smarter model... (one moment)": "Cambiando a un modelo más listo... (un momento)",
        "Couldn't switch models ({e})": "No pude cambiar de modelo ({e})",
        "Ready ({label}). Ask me anything.": "Listo ({label}). Pregúntame lo que quieras.",
        "In the background: {what}": "En segundo plano: {what}",
        "Screen added. Type or say your question, then Send.": "Pantalla añadida. Escribe o di tu pregunta y pulsa Enviar.",
        "Couldn't take the screenshot: {e}": "No pude capturar la pantalla: {e}",
        "One moment, I'm still busy... (your question is kept below)":
            "Un momento, sigo ocupado... (tu pregunta sigue abajo)",
        "What is on my screen? Tell me simply what to do next.":
            "¿Qué hay en mi pantalla? Dime de forma sencilla qué hacer ahora.",
        "Looking at your screen...": "Mirando tu pantalla...",
        "Looking at your screen... this takes a moment": "Mirando tu pantalla... tarda un momento",
        "Stopped.": "Detenido.",
        "I looked at your screen (click to see it big)": "Miré tu pantalla (haz clic para verla en grande)",
        "Click here to try again.": "Haz clic aquí para intentarlo de nuevo.",
        "One moment... I'll send your question as soon as I'm ready.": "Un momento... enviaré tu pregunta en cuanto esté listo.",
        "Type your question in the box first, then press Send.": "Escribe tu pregunta en el cuadro y luego pulsa Enviar.",
        "Switching to {model} once it has downloaded": "Cambiaré a {model} cuando termine de descargarse",
        "Thinking...": "Pensando...",
        "Answering...": "Respondiendo...",
        "Searching the web...": "Buscando en internet...",
        "Searching the web: {q}": "Buscando en internet: {q}",
        "Reading {site}...": "Leyendo {site}...",
        "Sources: {list}": "Fuentes: {list}",
        "Search the web for up-to-date answers": "Buscar en internet para respuestas al día",
        "Voice speed": "Velocidad de la voz",
        "Updating AId...": "Actualizando AId...",
        "(stopped)": "(detenido)",
        "Something went wrong: {e}": "Algo salió mal: {e}",
        "Microphone problem: {e}": "Problema con el micrófono: {e}",
        "Listening... I'll send when you stop talking.": "Escuchando... Lo envío cuando dejes de hablar.",
        "Understanding you...": "Entendiéndote...",
        "Speech problem: {e}": "Problema de voz: {e}",
        "I didn't hear anything. Try again a bit louder.": "No oí nada. Inténtalo otra vez un poco más alto.",
        "Typing...": "Escribiendo...",
        "Typed.": "Escrito.",
        "Typing problem: {e}": "Problema al escribir: {e}",
        "I can do this on your computer:": "Puedo hacer esto en tu computadora:",
        "Yes, do it": "Sí, hazlo",
        "No": "No",
        "Okay, I won't do it.": "Vale, no lo haré.",
        "Doing it...": "Haciéndolo...",
        "I want to run a command:": "Quiero ejecutar un comando:",
        "Run a command on your computer.": "Ejecutar un comando en tu computadora.",
        "Should I run this? Say or press Yes.": "¿Lo ejecuto? Di o pulsa Sí.",
        "Running...": "Ejecutando...",
        "Running the command...": "Ejecutando el comando...",
        "Okay, I won't run it.": "Vale, no lo ejecuto.",
        "Finished with error code {n}": "Terminó con código de error {n}",
        "Done ✓": "Hecho ✓",
        "I couldn't do that ({e}).": "No pude hacerlo ({e}).",
        "AId settings": "Ajustes de AId",
        "Language": "Idioma",
        "Read answers out loud": "Leer las respuestas en voz alta",
        "Text size": "Tamaño del texto",
        "Small": "Pequeño", "Normal": "Normal", "Large": "Grande", "Extra large": "Muy grande",
        "Advanced": "Avanzado",
        "AI model": "Modelo de IA",
        "Automatic ({label})": "Automático ({label})",
        ", may be too big": ", puede ser muy grande",
        "Close": "Cerrar",
        "This computer: {hw}": "Esta computadora: {hw}",
        "Kept free for other apps: {gb} GB": "Reservado para otras apps: {gb} GB",
        "Now using: {model}": "Usando ahora: {model}",
        "loading...": "cargando...",
        "Small (fastest)": "Pequeño (el más rápido)",
        "Medium": "Mediano",
        "Huge (smartest)": "Enorme (el más listo)",
        "No saved chats yet.": "Aún no hay charlas guardadas.",
        "Delete": "Borrar",
        "Delete?": "¿Borrar?",
        "Opened an earlier chat. Keep talking.": "Charla anterior abierta. Sigue hablando.",
        "Screenshot": "Captura",
        "Type \"{v}\"": "Escribir \"{v}\"",
        "Press {keys}": "Pulsar {keys}",
        "Getting {label} (first time only): {pct}%, {size}{eta}": "Descargando {label} (solo la primera vez): {pct}%, {size}{eta}",
        "{a:.1f} of {b:.1f} GB": "{a:.1f} de {b:.1f} GB",
        ", about {eta} left": ", faltan unos {eta}",
        "Loading {name}...": "Cargando {name}...",
        "{name} didn't work, trying smaller...": "{name} no funcionó, probando uno más pequeño...",
        "Getting speech ready (first time only)...": "Preparando el reconocimiento de voz (solo la primera vez)...",
        "the voice": "la voz",
        " (eyes)": " (vista)",
        "Using the basic voice (natural voice couldn't load: {e})": "Usando la voz básica (la voz natural no cargó: {e})",
        "More languages": "Más idiomas",
        "Search": "Buscar",
        "Speaking isn't available in {lang} yet. Please type.": "Todavía no se puede hablar en {lang}. Por favor, escribe.",
        "Translating the buttons into {lang}...": "Traduciendo los botones al {lang}...",
        "the translator": "el traductor",
    },
    "fr": {
        "Hi! I'm AId.\nType a question below, or press Talk and say it.\nPress \"Show my screen\" and I can see what you see.":
            "Bonjour ! Je suis AId.\nÉcrivez une question en bas, ou appuyez sur Parler et dites-la.\nAppuyez sur \"Montrer mon écran\" et je verrai ce que vous voyez.",
        "Settings": "Réglages",
        "New chat": "Nouvelle discussion",
        "Chats": "Discussions",
        "Back": "Retour",
        "Starting...": "Démarrage...",
        "Stop": "Arrêter",
        "Working out what to search...": "Je réfléchis à quoi chercher...",
        "You": "Vous",
        "Check your words, then press Send.": "Vérifiez vos mots, puis appuyez sur Envoyer.",
        "Copied the whole chat. Paste it with Ctrl+V.": "Toute la conversation est copiée. Collez avec Ctrl+V.",
        "Code": "Code",
        "Let me look at your screen. This takes a moment.": "Je regarde votre écran. Cela prend un moment.",
        "Let me look that up.": "Je vais chercher ça.",
        "Reading what I found...": "Je lis ce que j'ai trouvé...",
        "Double-checking the answer...": "Je vérifie la réponse...",
        "Double-check answers before reading them out (a little slower)": "Vérifier les réponses avant de les lire à voix haute (un peu plus lent)",
        "Copy": "Copier",
        "Copied!": "Copié !",
        "Interrupt": "Interrompre",
        "Sources:": "Sources :",
        "Talk": "Parler",
        "Done talking": "J'ai fini",
        "Stop listening": "Arrêter d'écouter",
        "Should I do it? Say yes or no.": "Je le fais ? Dites oui ou non.",
        "Say or press Yes to let me. I will not ask again.": "Dites ou appuyez sur Oui pour me laisser faire. Je ne redemanderai pas.",
        "May I look at your screen? Say or press Yes. I will not ask again.": "Puis-je regarder votre écran ? Dites ou appuyez sur Oui. Je ne redemanderai pas.",
        "Okay, I won't look.": "D'accord, je ne regarde pas.",
        "Ask before looking at my screen": "Demander avant de regarder mon écran",
        "Ask before pressing keys or typing": "Demander avant d'appuyer sur des touches ou d'écrire",
        "Talk is off. Press Talk to speak, or type.": "Parler est désactivé. Appuie sur Parler pour parler, ou écris.",
        "Hands-free: listen again after every answer": "Mains libres : écouter après chaque réponse",
        "Done talking ({n})": "J'ai fini ({n})",
        "Show my screen": "Montrer mon écran",
        "Send": "Envoyer",
        "Screen added. Now ask about it.": "Écran ajouté. Posez votre question.",
        "Remove": "Retirer",
        "Getting ready...": "Préparation...",
        "Couldn't start ({e}). Check internet and disk space, then click here.":
            "Impossible de démarrer ({e}). Vérifiez internet et l'espace disque, puis cliquez ici.",
        "Switching to a smarter model... (one moment)": "Passage à un modèle plus malin... (un instant)",
        "Couldn't switch models ({e})": "Impossible de changer de modèle ({e})",
        "Ready ({label}). Ask me anything.": "Prêt ({label}). Demandez-moi ce que vous voulez.",
        "In the background: {what}": "En arrière-plan : {what}",
        "Screen added. Type or say your question, then Send.": "Écran ajouté. Écrivez ou dites votre question, puis Envoyer.",
        "Couldn't take the screenshot: {e}": "Impossible de capturer l'écran : {e}",
        "One moment, I'm still busy... (your question is kept below)":
            "Un instant, je suis encore occupé... (votre question est gardée en bas)",
        "What is on my screen? Tell me simply what to do next.":
            "Qu'y a-t-il sur mon écran ? Dites-moi simplement quoi faire ensuite.",
        "Looking at your screen...": "Je regarde votre écran...",
        "Looking at your screen... this takes a moment": "Je regarde votre écran... cela prend un moment",
        "Stopped.": "Arrêté.",
        "I looked at your screen (click to see it big)": "J'ai regardé votre écran (cliquez pour l'agrandir)",
        "Click here to try again.": "Cliquez ici pour réessayer.",
        "One moment... I'll send your question as soon as I'm ready.": "Un instant... j'enverrai votre question dès que je suis prêt.",
        "Type your question in the box first, then press Send.": "Écrivez votre question dans la case, puis appuyez sur Envoyer.",
        "Switching to {model} once it has downloaded": "Passage à {model} une fois téléchargé",
        "Thinking...": "Je réfléchis...",
        "Answering...": "Je réponds...",
        "Searching the web...": "Je cherche sur internet...",
        "Searching the web: {q}": "Je cherche sur internet : {q}",
        "Reading {site}...": "Je lis {site}...",
        "Sources: {list}": "Sources : {list}",
        "Search the web for up-to-date answers": "Chercher sur internet pour des réponses à jour",
        "Voice speed": "Vitesse de la voix",
        "Updating AId...": "Mise à jour d'AId...",
        "(stopped)": "(arrêté)",
        "Something went wrong: {e}": "Un problème est survenu : {e}",
        "Microphone problem: {e}": "Problème de micro : {e}",
        "Listening... I'll send when you stop talking.": "J'écoute... J'envoie quand vous arrêtez de parler.",
        "Understanding you...": "Je vous comprends...",
        "Speech problem: {e}": "Problème de voix : {e}",
        "I didn't hear anything. Try again a bit louder.": "Je n'ai rien entendu. Réessayez un peu plus fort.",
        "Typing...": "J'écris...",
        "Typed.": "Écrit.",
        "Typing problem: {e}": "Problème d'écriture : {e}",
        "I can do this on your computer:": "Je peux faire ceci sur votre ordinateur :",
        "Yes, do it": "Oui, fais-le",
        "No": "Non",
        "Okay, I won't do it.": "D'accord, je ne le fais pas.",
        "Doing it...": "Je le fais...",
        "I want to run a command:": "Je voudrais exécuter une commande :",
        "Run a command on your computer.": "Exécuter une commande sur votre ordinateur.",
        "Should I run this? Say or press Yes.": "Je l'exécute ? Dites ou appuyez sur Oui.",
        "Running...": "Exécution...",
        "Running the command...": "J'exécute la commande...",
        "Okay, I won't run it.": "D'accord, je ne l'exécute pas.",
        "Finished with error code {n}": "Terminé avec le code d'erreur {n}",
        "Done ✓": "Fait ✓",
        "I couldn't do that ({e}).": "Je n'ai pas pu le faire ({e}).",
        "AId settings": "Réglages d'AId",
        "Language": "Langue",
        "Read answers out loud": "Lire les réponses à voix haute",
        "Text size": "Taille du texte",
        "Small": "Petit", "Normal": "Normal", "Large": "Grand", "Extra large": "Très grand",
        "Advanced": "Avancé",
        "AI model": "Modèle d'IA",
        "Automatic ({label})": "Automatique ({label})",
        ", may be too big": ", peut-être trop gros",
        "Close": "Fermer",
        "This computer: {hw}": "Cet ordinateur : {hw}",
        "Kept free for other apps: {gb} GB": "Gardé libre pour les autres apps : {gb} Go",
        "Now using: {model}": "Utilise : {model}",
        "loading...": "chargement...",
        "Small (fastest)": "Petit (le plus rapide)",
        "Medium": "Moyen",
        "Huge (smartest)": "Énorme (le plus malin)",
        "No saved chats yet.": "Aucune discussion enregistrée.",
        "Delete": "Supprimer",
        "Delete?": "Supprimer ?",
        "Opened an earlier chat. Keep talking.": "Discussion précédente ouverte. Continuez.",
        "Screenshot": "Capture",
        "Type \"{v}\"": "Écrire \"{v}\"",
        "Press {keys}": "Appuyer sur {keys}",
        "Getting {label} (first time only): {pct}%, {size}{eta}": "Téléchargement de {label} (une seule fois) : {pct} %, {size}{eta}",
        "{a:.1f} of {b:.1f} GB": "{a:.1f} sur {b:.1f} Go",
        ", about {eta} left": ", encore environ {eta}",
        "Loading {name}...": "Chargement de {name}...",
        "{name} didn't work, trying smaller...": "{name} n'a pas marché, essai d'un plus petit...",
        "Getting speech ready (first time only)...": "Préparation de la reconnaissance vocale (une seule fois)...",
        "the voice": "la voix",
        " (eyes)": " (vue)",
        "Using the basic voice (natural voice couldn't load: {e})": "Voix de base utilisée (la voix naturelle n'a pas chargé : {e})",
        "More languages": "Plus de langues",
        "Search": "Rechercher",
        "Speaking isn't available in {lang} yet. Please type.": "On ne peut pas encore parler en {lang}. Merci d'écrire.",
        "Translating the buttons into {lang}...": "Traduction des boutons en {lang}...",
        "the translator": "le traducteur",
    },
}
