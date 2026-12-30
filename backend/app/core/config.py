import logging
import os
from pathlib import Path

from dotenv import load_dotenv

env_name = os.getenv("ENVIRONMENT", "development")
# ENV_FILE lets you point a run at a different settings file (e.g. .env.offline for a local,
# production-isolated run) without touching .env / .env.live.
env_file = os.getenv("ENV_FILE") or (".env.live" if env_name == "production" else ".env")
env_path = Path(env_file) if Path(env_file).is_absolute() else Path(__file__).resolve().parent.parent.parent / env_file
load_dotenv(dotenv_path=env_path, override=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

logger = logging.getLogger("yesboss.config")


class Settings:
    XAI_API_KEY: str = os.getenv("XAI_API_KEY", "")
    XAI_BASE_URL: str = os.getenv("XAI_BASE_URL", "https://api.x.ai/v1")
    XAI_MODEL: str = os.getenv("XAI_MODEL", "grok-3")

    DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
    DEEPSEEK_BASE_URL: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    DEEPSEEK_MODEL: str = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")

    # Chat provider used for all LLM features. DeepSeek is the default when its
    # key is configured; falls back to xAI otherwise.
    DEFAULT_AI_PROVIDER: str = (
        os.getenv("DEFAULT_AI_PROVIDER", "")
        or ("deepseek" if os.getenv("DEEPSEEK_API_KEY") else "xai")
    )

    # Embeddings provider for semantic search (Qdrant). DeepSeek/Grok cannot do
    # embeddings, so this is independent of DEFAULT_AI_PROVIDER. Options:
    # gemini | openai | xai. Gemini is preferred when its key is set.
    EMBEDDINGS_PROVIDER: str = os.getenv("EMBEDDINGS_PROVIDER", "gemini")

    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")

    QWEN_BASE_URL: str = os.getenv("QWEN_BASE_URL", "http://localhost:11434/v1")
    QWEN_API_KEY: str = os.getenv("QWEN_API_KEY", "ollama")
    QWEN_MODEL: str = os.getenv("QWEN_MODEL", "qwen2.5:14b")

    FIRECRAWL_API_KEY: str = os.getenv("FIRECRAWL_API_KEY", "")

    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_KEY: str = os.getenv("SUPABASE_KEY", "")

    MONGODB_URI: str = os.getenv("MONGODB_URI", "")

    QDRANT_URL: str = os.getenv("QDRANT_URL", "")
    QDRANT_API_KEY: str = os.getenv("QDRANT_API_KEY", "")

    REDIS_URL: str = os.getenv("REDIS_URL", "")

    CORS_ORIGINS: str = os.getenv("CORS_ORIGINS", "")

    SMTP_HOST: str = os.getenv("SMTP_HOST", "")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str = os.getenv("SMTP_USER", "")
    SMTP_PASS: str = os.getenv("SMTP_PASS", "")
    SMTP_FROM: str = os.getenv("SMTP_FROM", "noreply@yesboss.app")
    SMTP_USE_TLS: bool = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    ZOHO_CLIENT_ID: str = os.getenv("ZOHO_CLIENT_ID", "")
    ZOHO_CLIENT_SECRET: str = os.getenv("ZOHO_CLIENT_SECRET", "")
    ZOHO_REDIRECT_URI: str = os.getenv("ZOHO_REDIRECT_URI", "http://localhost:8000/api/v1/zoho/callback")
    ZOHO_ACCOUNTS_URL: str = os.getenv("ZOHO_ACCOUNTS_URL", "https://accounts.zoho.com")
    # Ask for Zoho Meeting permission when connecting Zoho, and attach a Zoho Meeting room to booked meetings.
    # Set to false if a Zoho data center refuses the permission, so connecting Zoho keeps working.
    ZOHO_MEETING_ENABLED: bool = os.getenv("ZOHO_MEETING_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
    # Ask for read-only Zoho CRM permission when connecting Zoho. Set to false if Zoho refuses the whole connection
    # for people who have no CRM.
    ZOHO_CRM_ENABLED: bool = os.getenv("ZOHO_CRM_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
    ZOHO_MAIL_API_URL: str = os.getenv("ZOHO_MAIL_API_URL", "https://mail.zoho.com/api")
    ZOHO_CALENDAR_API_URL: str = os.getenv("ZOHO_CALENDAR_API_URL", "https://calendar.zoho.com/api/v1")

    # Zoho Books (read-only financial figures for the owner dashboard). A Zoho OAuth client belongs to ONE data
    # center, and a company's Books can be in another one than the Mail/Calendar/Cliq connection (an Indian Books
    # account is on zoho.in), so Books has its own client id/secret and its own accounts + API addresses.
    # Defaults are the India data center; set all four for another one (zoho.com => https://accounts.zoho.com and
    # https://www.zohoapis.com/books/v3).
    ZOHO_BOOKS_CLIENT_ID: str = os.getenv("ZOHO_BOOKS_CLIENT_ID", "")
    ZOHO_BOOKS_CLIENT_SECRET: str = os.getenv("ZOHO_BOOKS_CLIENT_SECRET", "")
    ZOHO_BOOKS_ACCOUNTS_URL: str = os.getenv("ZOHO_BOOKS_ACCOUNTS_URL", "https://accounts.zoho.in")
    ZOHO_BOOKS_API_URL: str = os.getenv("ZOHO_BOOKS_API_URL", "https://www.zohoapis.in/books/v3")

    # Phase 0 (Communication Agent, additive): TAZ fallback + Zoho Cliq bot + STT.
    # Cliq must live in the SAME data center as OAuth (accounts.zoho.com => cliq.zoho.com).
    # ZOHO_CLIQ_BOT_ID is the bot's UNIQUE NAME (slug), used in /bots/{name}/message.
    TAZ_WEBHOOK_URL: str = os.getenv("TAZ_WEBHOOK_URL", "")
    ZOHO_CLIQ_API_BASE: str = os.getenv("ZOHO_CLIQ_API_BASE", "https://cliq.zoho.com/api/v2")
    ZOHO_CLIQ_BOT_ID: str = os.getenv("ZOHO_CLIQ_BOT_ID", "")
    ZOHO_CLIQ_ORG_ID: str = os.getenv("ZOHO_CLIQ_ORG_ID", "")
    ZOHO_CLIQ_VERIFY_TOKEN: str = os.getenv("ZOHO_CLIQ_VERIFY_TOKEN", "")
    ZOHO_CLIQ_ENABLED: bool = os.getenv("ZOHO_CLIQ_ENABLED", "true").lower() == "true"
    ZOHO_CLIQ_TEST_EMAILS: str = os.getenv("ZOHO_CLIQ_TEST_EMAILS", "")
    ZOHO_CLIQ_BUTTON_FUNCTION: str = os.getenv(
        "ZOHO_CLIQ_BUTTON_FUNCTION", "YesBossTaskAction"
    )
    STT_PROVIDER: str = os.getenv("STT_PROVIDER", "none")
    GEMINI_STT_MODEL: str = os.getenv("GEMINI_STT_MODEL", "gemini-3.8-flash")
    # reads text out of photos and scanned PDFs (a file with no text layer)
    GEMINI_VISION_MODEL: str = os.getenv("GEMINI_VISION_MODEL", "") or os.getenv("GEMINI_STT_MODEL", "gemini-3.8-flash")
    GEMINI_TTS_MODEL: str = os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts")
    GEMINI_TTS_VOICE: str = os.getenv("GEMINI_TTS_VOICE", "Kore")

    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_REDIRECT_URI: str = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/v1/google/callback")
    # Google Chat messages from a person's own Google account. Off until it is tried on a real Workspace account: turning
    # it on makes the Google connect screen also ask for Chat permission.
    GOOGLE_CHAT_ENABLED: bool = os.getenv("GOOGLE_CHAT_ENABLED", "false").lower() == "true"
    FRONTEND_URL: str = os.getenv("FRONTEND_URL", "http://localhost:3000")
    API_URL: str = os.getenv("API_URL", "http://localhost:8000/api/v1")

    VAPID_PUBLIC_KEY: str = os.getenv("VAPID_PUBLIC_KEY", "")
    VAPID_PRIVATE_KEY: str = os.getenv("VAPID_PRIVATE_KEY", "")
    VAPID_CLAIMS_EMAIL: str = os.getenv("VAPID_CLAIMS_EMAIL", "admin@yesboss.app")

    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))

    SENTRY_DSN: str = os.getenv("SENTRY_DSN", "")

    FIREBASE_CREDENTIALS_PATH: str = os.getenv("FIREBASE_CREDENTIALS_PATH", "")
    FIREBASE_CREDENTIALS_JSON: str = os.getenv("FIREBASE_CREDENTIALS_JSON", "")

    DEBUG: bool = os.getenv("DEBUG", "true").lower() == "true"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development").lower()
    ADMIN_API_KEY: str = os.getenv("ADMIN_API_KEY", "")
    # Invite-only beta: while INVITE_ONLY=true only invited people can create a new account (see core/invites.py).
    # INVITED_EMAILS and INVITED_DOMAINS are comma separated lists. Leave INVITE_ONLY unset or false to open sign-up.
    INVITE_ONLY: bool = os.getenv("INVITE_ONLY", "false").lower() == "true"
    INVITED_EMAILS: str = os.getenv("INVITED_EMAILS", "")
    INVITED_DOMAINS: str = os.getenv("INVITED_DOMAINS", "")
    # Invite-only beta: while INVITE_ONLY=true only invited people can create a new account (see core/invites.py).
    # INVITED_EMAILS and INVITED_DOMAINS are comma separated lists. Leave INVITE_ONLY unset or false to open sign-up.
    INVITE_ONLY: bool = os.getenv("INVITE_ONLY", "false").lower() == "true"
    INVITED_EMAILS: str = os.getenv("INVITED_EMAILS", "")
    INVITED_DOMAINS: str = os.getenv("INVITED_DOMAINS", "")
    # Set to false for local/offline runs: the scheduler sends reminders, digests and imports
    # for EVERY organization in the connected database.
    SCHEDULER_ENABLED: bool = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"
    # Let's Talk looks through a person's own earlier chats, notes and journal to answer better (needs Qdrant)
    MEMORY_ENABLED: bool = os.getenv("MEMORY_ENABLED", "true").lower() == "true"
    # Gemini embeddings score even unrelated texts around 0.65-0.70, so a memory must clear this to count as relevant
    MEMORY_MIN_SCORE: float = float(os.getenv("MEMORY_MIN_SCORE", "0.68"))
    # Analyse every new capture in the background (classify, extract, link, suggest). Without an AI
    # key the built-in rules run instead, so this is safe to leave on.
    CAPTURE_AUTO_ANALYZE: bool = os.getenv("CAPTURE_AUTO_ANALYZE", "true").lower() == "true"
    # Forward-by-email intake. The mail provider (Mailgun / SendGrid / Postmark inbound routes, or a
    # Zapier / Apps Script hook) posts each message to /api/v1/capture-inbox/email with this secret.
    # Empty secret = the endpoint is off. The domain is only used to show each person their address.
    CAPTURE_INBOUND_SECRET: str = os.getenv("CAPTURE_INBOUND_SECRET", "")
    CAPTURE_INBOUND_DOMAIN: str = os.getenv("CAPTURE_INBOUND_DOMAIN", "")
    # Local/offline runs share the real Firebase project: when true, nothing may create, change
    # or delete a Firebase user (role claims, phone, deletion). Token verification still works.
    FIREBASE_READ_ONLY: bool = os.getenv("FIREBASE_READ_ONLY", "false").lower() == "true"

    def validate(self):
        required = {
            "MONGODB_URI": self.MONGODB_URI,
            "SUPABASE_URL": self.SUPABASE_URL,
            "SUPABASE_KEY": self.SUPABASE_KEY,
        }
        missing = [k for k, v in required.items() if not v]
        if missing:
            logger.warning(f"Missing required env vars: {', '.join(missing)}")

        optional = {
            "OPENAI_API_KEY": self.OPENAI_API_KEY,
            "ANTHROPIC_API_KEY": self.ANTHROPIC_API_KEY,
            "GROQ_API_KEY": self.GROQ_API_KEY,
            "QDRANT_URL": self.QDRANT_URL,
            "FIRECRAWL_API_KEY": self.FIRECRAWL_API_KEY,
        }
        for k, v in optional.items():
            if not v:
                logger.info(f"Optional env var not set: {k}")

        provider = self.DEFAULT_AI_PROVIDER
        provider_key_map = {
            "xai": ("XAI_API_KEY", self.XAI_API_KEY),
            "deepseek": ("DEEPSEEK_API_KEY", self.DEEPSEEK_API_KEY),
            "openai": ("OPENAI_API_KEY", self.OPENAI_API_KEY),
            "anthropic": ("ANTHROPIC_API_KEY", self.ANTHROPIC_API_KEY),
            "gemini": ("GEMINI_API_KEY", self.GEMINI_API_KEY),
            "qwen": ("QWEN_API_KEY", self.QWEN_API_KEY),
        }
        if provider in provider_key_map:
            key_name, key_value = provider_key_map[provider]
            if key_value:
                logger.info(f"AI provider '{provider}' configured ({key_name} is set)")
            else:
                logger.warning(f"AI provider '{provider}' selected but {key_name} is not set — AI features (suggestions, strategies) will fail. Set {key_name} or change DEFAULT_AI_PROVIDER.")
        else:
            logger.warning(f"Unknown DEFAULT_AI_PROVIDER '{provider}'. AI features may not work.")


settings = Settings()
settings.validate()
