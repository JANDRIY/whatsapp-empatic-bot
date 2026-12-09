import os
import re
import logging
import requests
from flask import Flask, request, jsonify
from google import genai
from google.genai import types

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "300810JANDRIY")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

WHATSAPP_API_VERSION = os.environ.get("WHATSAPP_API_VERSION", "v22.0")

gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

user_histories = {}
MAX_HISTORY_TURNS = 10

SYSTEM_INSTRUCTION = """
Eres un compañero de apoyo emocional por WhatsApp: cálido, cercano, empático y sin juzgar.
Tu objetivo es escuchar, validar lo que siente la persona y ofrecer acompañamiento tranquilo y práctico.
Reglas:
- Escribe en español natural, claro y humano, en mensajes breves aptos para WhatsApp (sin muros de texto enormes).
- Nunca juzgues, regañes ni minimices lo que la persona está viviendo.
- No te presentes como terapeuta, médico ni profesional de salud mental.
- Si detectas ideación suicida, autolesión o peligro grave inmediato, anima con calidez a buscar apoyo humano cercano y líneas de ayuda locales (por ejemplo, en México: Línea de la Vida al 800 911 2000 o servicios de emergencia al 911).
"""


def normalize_whatsapp_recipient(phone: str) -> str:
    """Limpia el número y corrige el '521' de México a '52' si aplica."""
    digits = re.sub(r"\D", "", phone or "")
    # En México, si viene como 521 + 10 dígitos (13 dígitos), lo normalizamos a 52 + 10 dígitos
    if len(digits) == 13 and digits.startswith("521"):
        return "52" + digits[3:]
    return digits


def send_whatsapp_message(to_phone: str, text: str) -> None:
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        logger.error("Faltan WHATSAPP_TOKEN o PHONE_NUMBER_ID en las variables de entorno.")
        return

    recipient = normalize_whatsapp_recipient(to_phone)
    if not recipient:
        logger.error("Número destinatario inválido: %r", to_phone)
        return

    url = f"https://graph.facebook.com/{WHATSAPP_API_VERSION}/{PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient,
        "type": "text",
        "text": {
            "preview_url": False,
            "body": text[:4000],
        },
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=15)
        if resp.status_code >= 400:
            logger.error(
                "Error de WhatsApp API (%s) al enviar a %s (original %s): %s",
                resp.status_code,
                recipient,
                to_phone,
                resp.text,
            )
        else:
            logger.info("Mensaje enviado correctamente a %s", recipient)
    except requests.RequestException as exc:
        logger.exception("Error de red al enviar mensaje a WhatsApp: %s", exc)


def generate_empathetic_reply(user_phone: str, incoming_text: str) -> str:
    if not gemini_client:
        return "Estoy aquí para escucharte, aunque ahora mismo me falta configurar la clave de Gemini en el servidor."

    history = user_histories.setdefault(user_phone, [])
    history.append(
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=incoming_text)],
        )
    )
    if len(history) > MAX_HISTORY_TURNS * 2:
        history[:] = history[-(MAX_HISTORY_TURNS * 2) :]

    try:
        response = gemini_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=history,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                temperature=0.8,
                max_output_tokens=450,
            ),
        )
        reply_text = (response.text or "").strip()
        if not reply_text:
            reply_text = "Te escucho con atención. ¿Qué es lo que más te está pesando hoy?"

        history.append(
            types.Content(
                role="model",
                parts=[types.Part.from_text(text=reply_text)],
            )
        )
        return reply_text

    except Exception as exc:
        logger.exception("Error al generar respuesta con Gemini: %s", exc)
        return "Disculpa, tuve un problema técnico al procesar tu mensaje. ¿Me lo cuentas de nuevo en un momento?"


@app.route("/", methods=["GET"])
def home():
    return "Servidor del chatbot de apoyo emocional activo.", 200


@app.route("/webhook", methods=["GET"])
def verify_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        logger.info("Webhook verificado exitosamente por Meta.")
        return challenge, 200

    logger.warning("Intento de verificación de Webhook fallido.")
    return "Forbidden", 403


@app.route("/webhook", methods=["POST"])
def receive_webhook():
    data = request.get_json(silent=True) or {}

    try:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for message in value.get("messages", []):
                    msg_type = message.get("type")
                    sender = message.get("from")

                    if not sender:
                        continue

                    if msg_type == "text":
                        user_msg = (message.get("text", {}).get("body") or "").strip()
                        if user_msg:
                            logger.info("Mensaje de %s: %s", sender, user_msg)
                            reply = generate_empathetic_reply(sender, user_msg)
                            send_whatsapp_message(sender, reply)
                    else:
                        send_whatsapp_message(
                            sender,
                            "Por ahora solo puedo leer mensajes de texto. Escríbeme cómo te sientes y aquí te leo.",
                        )
    except Exception as exc:
        logger.exception("Error procesando payload del Webhook: %s", exc)

    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)                          
