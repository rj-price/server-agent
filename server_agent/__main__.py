"""Daily server health check: report to Telegram, with an LLM diagnosis for criticals."""

import argparse
import logging

from server_agent import health, llm, messages, telegram
from server_agent.config import Settings

logger = logging.getLogger("server_agent")


def build_message(settings: Settings) -> str:
    report, raw_json = health.get_health_report(settings.server_health_cmd)
    logger.info("Status: %s (%d critical, %d warnings)", report.overall_status, len(report.criticals), len(report.warnings))

    if report.overall_status != "CRITICAL":
        return messages.summary_message(report)

    try:
        full_report = health.get_full_report(settings.server_health_cmd)
        context = health.gather_context(report)
        diagnosis = llm.diagnose(
            settings.openrouter_api_key.get_secret_value(), settings.openrouter_model, report, raw_json, full_report, context
        )
        return messages.critical_message(report, diagnosis)
    except Exception as e:
        logger.exception("Diagnosis failed")
        return messages.critical_message(report, None, diagnosis_error=str(e))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Print the message instead of sending it")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # httpx logs request URLs at INFO, which would put the bot token in agent.log
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = Settings()
    try:
        text = build_message(settings)
    except Exception as e:
        logger.exception("Run failed")
        text = messages.error_message(e)

    if args.dry_run:
        print(text)
        return
    telegram.send_message(settings.telegram_bot_token.get_secret_value(), settings.telegram_chat_id, text)
    logger.info("Sent Telegram message (%d chars)", len(text))


if __name__ == "__main__":
    main()
