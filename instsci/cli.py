"""CLI interface for InstSci."""

import json
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

# Fix Windows console encoding for Unicode output
if sys.platform == "win32":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import typer
from rich.console import Console
from rich.table import Table

from .config import Config
from .fetcher import PaperFetcher
from .schools import get_school, list_schools, search_schools
from .sources import semantic_scholar

app = typer.Typer(
    name="instsci",
    help="Fetch academic papers via institutional access, Open Access, or arXiv.",
    no_args_is_help=True,
)
jobs_app = typer.Typer(help="Manage long-running InstSci browser jobs.", no_args_is_help=True)
app.add_typer(jobs_app, name="jobs")
console = Console()


def _setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _apply_browser_flags(
    cfg: Config,
    *,
    browser_backend: str = "",
    browser_headless: bool = False,
    ego_lite_cdp_url: str = "",
    ego_lite_executable: str = "",
) -> None:
    """Apply per-command browser overrides without persisting them."""
    if browser_backend:
        cfg.browser_backend = browser_backend
    if browser_headless:
        cfg.browser_headless = True
    if ego_lite_cdp_url:
        cfg.ego_lite_cdp_url = ego_lite_cdp_url
    if ego_lite_executable:
        cfg.ego_lite_executable = ego_lite_executable


def _ensure_email(config: Config):
    """Prompt user to set email if not configured (needed for Unpaywall)."""
    if not config.email:
        console.print("[yellow]Email not configured (needed for Unpaywall OA detection).[/yellow]")
        email = typer.prompt("Enter your email address")
        config.email = email
        config.save()
        console.print(f"[green]Email saved: {email}[/green]")


def _school_type_label(school_type: str) -> str:
    return {
        "webvpn": "CampusPortal",
        "easyconnect": "CampusConnector",
        "atrust": "CampusConnector",
        "ezproxy": "LibraryPortal",
    }.get(school_type, school_type)


def _apply_school_config(cfg: Config, school: str):
    entry = get_school(school)
    cfg.school = entry.name
    if entry.school_type == "ezproxy":
        cfg.ezproxy_base_url = entry.host
        cfg.webvpn_base_url = ""
    else:
        cfg.webvpn_base_url = entry.host
        cfg.ezproxy_base_url = ""
    return entry


def _access_url(cfg: Config) -> str:
    return cfg.ezproxy_base_url or cfg.webvpn_base_url


def _mask_secret(value: str) -> str:
    if not value:
        return "(not set)"
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}...{value[-4:]}"


def _configured_subscription_institution(cfg: Config) -> str:
    """Return the configured subscription institution search text, if any."""
    return (
        cfg.carsi_idp_name
        or cfg.institution_name_en
        or cfg.institution_name_zh
        or cfg.school
        or ""
    ).strip()


def _configured_institution_aliases(cfg: Config, primary: str = "") -> tuple[str, ...]:
    values = [
        primary,
        cfg.carsi_idp_name,
        cfg.institution_name_en,
        cfg.institution_name_zh,
        cfg.school,
    ]
    return tuple(dict.fromkeys(str(value or "").strip() for value in values if str(value or "").strip()))


def _resolve_subscription_institution(
    cfg: Config,
    institution: str,
    *,
    prompt: bool = True,
) -> str:
    """Resolve institution text without hard-coding any school as the default."""
    explicit = institution.strip()
    if explicit:
        cfg.carsi_enabled = True
        cfg.carsi_idp_name = explicit
        if explicit.isascii():
            cfg.institution_name_en = explicit
        else:
            cfg.institution_name_zh = explicit
        cfg.save()
        return explicit

    configured = _configured_subscription_institution(cfg)
    if configured:
        return configured

    if not prompt:
        console.print(
            "[red]Subscription institution is required.[/red] "
            "Pass --institution or run: instsci setup --school \"Your Institution\""
        )
        raise typer.Exit(1)

    console.print(
        "[yellow]Subscription institution is required for closed-access publisher PDFs.[/yellow]"
    )
    console.print(
        "[dim]Use the institution that owns your subscription, e.g. the name shown in "
        "OpenAthens/Shibboleth/CARSI login pages.[/dim]"
    )
    value = typer.prompt("Subscription institution").strip()
    if not value:
        console.print("[red]Subscription institution cannot be empty.[/red]")
        raise typer.Exit(1)
    english_name = typer.prompt("Institution English name (optional)", default="", show_default=False).strip()
    local_name = typer.prompt("Institution Chinese/local name (optional)", default="", show_default=False).strip()

    cfg.carsi_enabled = True
    cfg.carsi_idp_name = english_name or local_name or value
    cfg.institution_name_en = english_name or (value if value.isascii() else cfg.institution_name_en)
    cfg.institution_name_zh = local_name or (value if not value.isascii() else cfg.institution_name_zh)
    cfg.save()
    return cfg.carsi_idp_name


def _read_paper_records(file: Path):
    parsed = _load_paper_input(file)
    if parsed.unresolved:
        lines = ", ".join(str(row["line"]) for row in parsed.unresolved[:10])
        console.print(f"[red]Unresolved input rows: {lines}.[/red]")
        console.print("Run instsci queue on this file to retain unresolved rows and split publisher groups.")
        raise typer.Exit(1)
    if parsed.duplicates:
        console.print(f"[dim]Removed {parsed.duplicates} duplicate DOI rows.[/dim]")
    return parsed.records


def _load_paper_input(file: Path):
    import csv
    from .paper_input import read_paper_input

    try:
        return read_paper_input(file)
    except (OSError, ValueError, csv.Error) as exc:
        console.print(f"[red]Cannot read paper input: {exc}[/red]")
        raise typer.Exit(1) from exc


def _record_payload(records) -> list[dict[str, str]]:
    return [
        {"doi": record.doi, "title": record.title, "published": record.published, "url": record.url}
        for record in records
    ]


def _resolve_papers_profile(records, publisher: str):
    from .publisher_profiles import get_publisher_profile, infer_publisher_profile, list_publisher_profiles

    if publisher.strip().lower() == "auto":
        inferred = [infer_publisher_profile(record.doi) for record in records]
        profiles = {profile for profile in inferred if profile is not None}
        if len(profiles) != 1 or len(profiles) != len(set(inferred)):
            console.print("[red]Could not infer one publisher for all DOIs.[/red]")
            console.print("Run instsci queue on this file to split it into publisher groups.")
            console.print(f"[yellow]Use --publisher with one of: {', '.join(list_publisher_profiles())}.[/yellow]")
            raise typer.Exit(1)
        return profiles.pop()

    try:
        return get_publisher_profile(publisher)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc


def _broker_key_for_profile(profile, publisher: str) -> str:
    profile_key_arg = publisher.strip().lower().replace(" ", "-")
    if profile_key_arg and profile_key_arg != "auto":
        return profile_key_arg
    return profile.name.lower().replace(" ", "-")


def _normalize_carsi_portal_preauth(
    *,
    profile,
    supplementary_only: bool,
    carsi_portal_preauth: bool,
) -> bool:
    if not carsi_portal_preauth:
        return False
    if supplementary_only and str(getattr(profile, "name", "")).lower() == "science":
        console.print(
            "[yellow]Science/AAAS supplementary-only runs start from article pages; "
            "ignoring --carsi-portal-preauth for this route.[/yellow]"
        )
        return False
    return True


def _ensure_session_broker(
    *,
    broker_publisher: str,
    cfg: Config,
    institution: str,
    broker_ttl: int,
) -> bool:
    from . import session_broker

    if not session_broker.broker_is_running(broker_publisher):
        console.print(f"[dim]Starting publisher session broker: {broker_publisher}[/dim]")
        session_broker.start_broker_process(
            publisher=broker_publisher,
            browser_profile=cfg.chrome_profile_dir,
            institution=institution,
            ttl_seconds=broker_ttl,
            cwd=Path.cwd(),
            browser_backend=cfg.browser_backend,
            browser_headless=bool(cfg.browser_headless),
            ego_lite_cdp_url=cfg.ego_lite_cdp_url,
            ego_lite_executable=cfg.ego_lite_executable,
        )
        deadline = time.time() + 30
        while time.time() < deadline and not session_broker.broker_is_running(broker_publisher):
            time.sleep(1)
    return session_broker.broker_is_running(broker_publisher)


def _enqueue_papers_job(
    *,
    profile,
    broker_publisher: str,
    records,
    run_dir: Path,
    cfg: Config,
    institution: str,
    institution_aliases: tuple[str, ...],
    login_timeout: int,
    pdf_timeout: int,
    post_login_hold: int,
    post_run_hold: int,
    carsi_portal_preauth: bool,
    include_supplementary: bool,
    supplementary_only: bool,
    supplementary_fast: bool,
    command: str,
    parent_job_id: str = "",
    retry_failed: bool = True,
    target_verified: int = 0,
    attempt_cache: str = "",
    skip_attempted: bool = False,
) -> dict:
    from . import job_store, session_broker

    broker_job = session_broker.enqueue_broker_job(
        publisher=broker_publisher,
        records=_record_payload(records),
        output_dir=str(run_dir),
        institution=institution,
        institution_aliases=list(institution_aliases),
        login_timeout=login_timeout,
        pdf_timeout=pdf_timeout,
        post_login_hold=post_login_hold,
        post_run_hold=post_run_hold,
        carsi_portal_preauth=carsi_portal_preauth,
        include_supplementary=include_supplementary,
        supplementary_only=supplementary_only,
        supplementary_fast=supplementary_fast,
        retry_failed=retry_failed,
        target_verified=target_verified or None,
        attempt_cache=attempt_cache,
        skip_attempted=skip_attempted,
    )
    return job_store.create_job(
        publisher=profile.name,
        broker_publisher=broker_publisher,
        records=_record_payload(records),
        output_dir=str(run_dir),
        institution=institution,
        institution_aliases=list(institution_aliases),
        browser_profile=cfg.chrome_profile_dir,
        broker_job=broker_job,
        command=command,
        login_timeout=login_timeout,
        pdf_timeout=pdf_timeout,
        post_login_hold=post_login_hold,
        post_run_hold=post_run_hold,
        carsi_portal_preauth=carsi_portal_preauth,
        include_supplementary=include_supplementary,
        supplementary_only=supplementary_only,
        supplementary_fast=supplementary_fast,
        retry_failed=retry_failed,
        target_verified=target_verified,
        attempt_cache=attempt_cache,
        skip_attempted=skip_attempted,
        parent_job_id=parent_job_id,
    )


def _print_job_submitted(job: dict) -> None:
    console.print(f"[green]Job submitted:[/green] {job['id']}")
    console.print(f"[dim]Status:[/dim] instsci jobs status {job['id']}")
    console.print(f"[dim]Tail:[/dim] instsci jobs tail {job['id']}")
    console.print(f"[dim]Output:[/dim] {job['output_dir']}")


def _print_publisher_download_summary(summary: dict, *, supplementary_only: bool = False) -> None:
    if summary.get("error"):
        console.print(f"[red]Broker error:[/red] {summary['error']}")
    if supplementary_only or bool(summary.get("supplementary_only")):
        console.print(
            f"[bold]Done:[/bold] {summary.get('success', 0)}/{summary.get('count', 0)} records with supplementary files, "
            f"{summary.get('supplementary_count', 0)} supplementary files."
        )
    else:
        console.print(
            f"[bold]Done:[/bold] {summary.get('success', 0)}/{summary.get('count', 0)} verified PDFs, "
            f"{summary.get('unverified', 0)} unverified PDFs."
        )
    if summary.get("pdf_dir"):
        console.print(f"[dim]PDF dir: {summary['pdf_dir']}[/dim]")
    if summary.get("manifest"):
        console.print(f"[dim]Manifest: {summary['manifest']}[/dim]")
    if summary.get("failure_categories"):
        console.print(f"Failure categories: {summary['failure_categories']}")
        if summary["failure_categories"].get("human_action"):
            console.print("Complete login or verification in the visible browser, then resume the job.")


def _print_jobs_table(jobs: list[dict]) -> None:
    table = Table(title="InstSci Jobs")
    table.add_column("Job")
    table.add_column("Status")
    table.add_column("Publisher")
    table.add_column("Records")
    table.add_column("Output", overflow="fold")
    for job in jobs:
        table.add_row(
            str(job.get("id", "")),
            str(job.get("status", "")),
            str(job.get("publisher", "")),
            str(job.get("record_count") or len(job.get("records") or [])),
            str(job.get("output_dir", "")),
        )
    console.print(table)


def _path_status(path_value: str) -> tuple[str, str]:
    if not path_value:
        return "missing", ""
    path = Path(path_value)
    return ("ok" if path.exists() else "missing", str(path))


def _show_setup_check(cfg: Config) -> bool:
    checks: list[tuple[str, str, str]] = []
    subscription_institution = _configured_subscription_institution(cfg)
    checks.append((
        "Subscription institution",
        "ok" if subscription_institution else "missing",
        subscription_institution or "set with --institution-en/--institution-cn or --federated-school",
    ))
    checks.append(("Campus school", "ok" if cfg.school else "optional", cfg.school or "optional; set with --school for campus gateways"))
    checks.append(("Access URL", "ok" if _access_url(cfg) else "optional", _access_url(cfg) or "optional; derived from --school"))
    federated_ready = (not cfg.carsi_enabled) or bool(subscription_institution)
    checks.append((
        "Federated login",
        "ok" if federated_ready else "missing",
        subscription_institution or ("disabled" if not cfg.carsi_enabled else "set with --federated-school"),
    ))
    aliases = ", ".join(_configured_institution_aliases(cfg))
    checks.append((
        "Institution names",
        "ok" if aliases else "missing",
        aliases or "set with --institution-en and/or --institution-cn",
    ))
    for label, path_value in [
        ("Output dir", cfg.output_dir),
        ("Cache dir", cfg.cache_dir),
        ("Chrome profile", cfg.chrome_profile_dir),
        ("Session dir", cfg.carsi_cookie_dir),
    ]:
        status, detail = _path_status(path_value)
        checks.append((label, status, detail))

    table = Table(title="InstSci Environment Check")
    table.add_column("Item", width=18)
    table.add_column("Status", width=10)
    table.add_column("Detail", overflow="fold")
    ready = True
    for label, status, detail in checks:
        if status == "missing":
            ready = False
        style = "green" if status == "ok" else ("cyan" if status == "optional" else "yellow")
        table.add_row(label, f"[{style}]{status}[/{style}]", detail)
    console.print(table)
    return ready


@app.command()
def setup(
    school: str = typer.Option("", "--school", help="Set institution by school name or partial match."),
    institution_cn: str = typer.Option("", "--institution-cn", "--school-cn", help="Set the institution's Chinese/local name for publisher login matching."),
    institution_en: str = typer.Option("", "--institution-en", "--school-en", help="Set the institution's English name for publisher login matching."),
    email: str = typer.Option("", "--email", help="Set email for Open Access metadata services."),
    output_dir: str = typer.Option("", "--output-dir", help="Set the default PDF output directory."),
    federated: bool = typer.Option(True, "--federated/--no-federated", help="Enable browser federated institutional login."),
    federated_school: str = typer.Option("", "--federated-school", help="Override the school name shown in publisher login pages."),
    check: bool = typer.Option(False, "--check", help="Check environment without changing configuration."),
):
    """One-step environment setup for institutional paper downloads."""
    cfg = Config.load()
    changed = False
    school_entry = None

    has_setter = any([school, institution_cn, institution_en, email, output_dir, federated_school]) or not federated
    if check and not has_setter:
        if not _show_setup_check(cfg):
            raise typer.Exit(2)
        return

    if school:
        try:
            school_entry = _apply_school_config(cfg, school)
        except ValueError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(1) from exc
        changed = True

    if email:
        cfg.email = email
        changed = True

    if institution_cn:
        cfg.institution_name_zh = institution_cn
        changed = True

    if institution_en:
        cfg.institution_name_en = institution_en
        changed = True

    if output_dir:
        cfg.output_dir = output_dir
        changed = True

    if federated and (school or federated_school or institution_en or institution_cn or cfg.carsi_idp_name or cfg.school):
        cfg.carsi_enabled = True
        if federated_school:
            cfg.carsi_idp_name = federated_school
        elif institution_en:
            cfg.carsi_idp_name = institution_en
        elif institution_cn:
            cfg.carsi_idp_name = institution_cn
        elif school_entry is not None:
            cfg.carsi_idp_name = school_entry.name
        elif cfg.school and not cfg.carsi_idp_name:
            cfg.carsi_idp_name = cfg.school
        changed = True
    elif not federated:
        cfg.carsi_enabled = False
        changed = True

    cfg.ensure_dirs()
    if changed:
        cfg.save()

    ready = bool(_configured_subscription_institution(cfg))
    if ready:
        console.print("[green]Environment ready.[/green]")
    else:
        console.print("[yellow]Environment prepared, but institution access is incomplete.[/yellow]")
    if school_entry is not None:
        type_label = _school_type_label(school_entry.school_type)
        console.print(f"  School:       {school_entry.name} ({type_label})")
        console.print(f"  Access URL:   {_access_url(cfg)}")
        if school_entry.school_type in {"easyconnect", "atrust"}:
            console.print("[yellow]This school needs a local campus connector before downloading.[/yellow]")
            console.print("  Set it with: [cyan]instsci config-cmd --connector-url socks5://127.0.0.1:1080[/cyan]")
    if cfg.institution_name_en:
        console.print(f"  Institution EN: {cfg.institution_name_en}")
    if cfg.institution_name_zh:
        console.print(f"  Institution CN: {cfg.institution_name_zh}")
    console.print(f"  Output dir:   {cfg.output_dir}")
    console.print(f"  Browser dir:  {cfg.chrome_profile_dir}")
    console.print(f"  Sessions dir: {cfg.carsi_cookie_dir}")
    console.print("[dim]Next: instsci papers dois.txt --publisher auto[/dim]")
    console.print("[dim]If SSO, 2FA, or CAPTCHA appears, complete it once in the opened browser window.[/dim]")

    if (check or not ready) and not _show_setup_check(cfg):
        raise typer.Exit(2)


@app.command()
def login(
    force: bool = typer.Option(False, "--force", "-f", help="Force re-login even if session is valid."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging."),
):
    """Initialize or refresh institutional access session."""
    _setup_logging(verbose)
    config = Config.load()
    fetcher = PaperFetcher(config)

    console.print("[bold]Checking institutional access session...[/bold]")
    if fetcher.auth.login(force=force):
        console.print("[green]Institutional access session is active.[/green]")
    else:
        console.print("[red]Failed to authenticate institutional access.[/red]")
        raise typer.Exit(1)


@app.command()
def fetch(
    identifier: str = typer.Argument(help="DOI or URL of the paper to fetch."),
    output: str = typer.Option("", "--output", "-o", help="Output directory for PDFs."),
    format: str = typer.Option("json", "--format", "-f", help="Output format: json, markdown, text."),
    text_only: bool = typer.Option(False, "--text-only", "-t", help="Output only plain text (minimal tokens)."),
    no_cache: bool = typer.Option(False, "--no-cache", help="Bypass cache."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging."),
    browser_backend: str = typer.Option("", "--browser-backend", help="Browser backend: patchright, cloakbrowser, camoufox, ego-lite."),
    browser_headless: bool = typer.Option(False, "--browser-headless", help="Run the browser headless (institutional SSO needs a visible window)."),
    ego_lite_cdp_url: str = typer.Option("", "--ego-lite-cdp-url", help="ego lite CDP endpoint, e.g. http://127.0.0.1:9351."),
    ego_lite_executable: str = typer.Option("", "--ego-lite-executable", help="ego lite executable for optional auto-launch."),
):
    """Fetch a single paper by DOI or URL."""
    _setup_logging(verbose)
    config = Config.load()
    _apply_browser_flags(
        config,
        browser_backend=browser_backend,
        browser_headless=browser_headless,
        ego_lite_cdp_url=ego_lite_cdp_url,
        ego_lite_executable=ego_lite_executable,
    )
    _ensure_email(config)
    if output:
        config.output_dir = output

    fetcher = PaperFetcher(config)
    try:
        console.print(f"[bold]Fetching:[/bold] {identifier}")
        result = fetcher.fetch_with_result(identifier, use_cache=not no_cache)
        paper = result.paper

        if result.status != "success":
            console.print(f"[yellow]Status: {result.status} ({result.reason or result.quality})[/yellow]")
            if result.next_action:
                console.print(f"[yellow]Next: {result.next_action.message}[/yellow]")
                if result.next_action.command:
                    console.print(f"[dim]{result.next_action.command}[/dim]")

        if text_only:
            console.print(result.to_text())
        elif format == "markdown":
            console.print(result.to_markdown())
        elif format == "text":
            console.print(result.to_text())
        else:
            console.print(result.to_json())

        if paper.pdf_path:
            console.print(f"\n[dim]PDF saved to: {paper.pdf_path}[/dim]")
        console.print(f"[dim]Source: {paper.source}[/dim]")

    finally:
        fetcher.close()


@app.command("queue")
def queue(
    file: Path = typer.Argument(help="UTF-8 DOI list, CSV or TSV file."),
    output: str = typer.Option("", "--output", "-o", help="New directory for publisher CSVs and queue.json."),
):
    """Plan publisher groups offline and retain unresolved rows for correction."""
    from .paper_input import write_publisher_queue

    parsed = _load_paper_input(file)
    directory = Path(output) if output else Path("runs") / f"queue_{datetime.now():%Y%m%d_%H%M%S_%f}"
    try:
        manifest = write_publisher_queue(parsed, directory)
    except OSError as exc:
        console.print(f"[red]Cannot write queue (use a new output directory): {exc}[/red]")
        raise typer.Exit(1) from exc
    console.print_json(data=manifest)
    console.print(f"Queue saved to: {directory.resolve() / 'queue.json'}")


@app.command()
def batch(
    file: Path = typer.Argument(help="UTF-8 DOI list, CSV or TSV file."),
    output: str = typer.Option("", "--output", "-o", help="Output directory."),
    format: str = typer.Option("json", "--format", "-f", help="Output format: json, markdown, text."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging."),
):
    """Fetch multiple papers from a file of DOIs."""
    _setup_logging(verbose)

    if not file.exists():
        console.print(f"[red]File not found: {file}[/red]")
        raise typer.Exit(1)

    dois = [record.doi for record in _read_paper_records(file)]

    if not dois:
        console.print("[yellow]No DOIs found in file.[/yellow]")
        raise typer.Exit(0)

    console.print(f"[bold]Found {len(dois)} DOIs to fetch.[/bold]")

    config = Config.load()
    if output:
        config.output_dir = output

    fetcher = PaperFetcher(config)
    results_dir = Path(config.output_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    succeeded = 0
    failed = 0

    try:
        for i, doi in enumerate(dois, 1):
            console.print(f"\n[bold][{i}/{len(dois)}][/bold] Fetching: {doi}")
            try:
                paper = fetcher.fetch(doi)
                if paper.full_text:
                    succeeded += 1
                    # Save result
                    safe_name = doi.replace("/", "_").replace(":", "_")
                    if format == "markdown":
                        out_file = results_dir / f"{safe_name}.md"
                        out_file.write_text(paper.to_markdown(), encoding="utf-8")
                    elif format == "text":
                        out_file = results_dir / f"{safe_name}.txt"
                        out_file.write_text(paper.to_text(), encoding="utf-8")
                    else:
                        out_file = results_dir / f"{safe_name}.json"
                        out_file.write_text(paper.to_json(), encoding="utf-8")
                    console.print(f"  [green]OK[/green] → {out_file.name}")
                else:
                    failed += 1
                    console.print("  [yellow]No full text extracted[/yellow]")
            except Exception as e:
                failed += 1
                console.print(f"  [red]Error: {e}[/red]")

        console.print(f"\n[bold]Done:[/bold] {succeeded} succeeded, {failed} failed out of {len(dois)}.")

    finally:
        fetcher.close()


@app.command("est-batch")
def est_batch(
    year: int = typer.Option(2026, "--year", help="Publication year."),
    limit: int = typer.Option(20, "--limit", "-n", help="Number of EST articles."),
    output: str = typer.Option("", "--output", "-o", help="Run output directory."),
    retry_failed: bool = typer.Option(True, "--retry/--no-retry", help="Retry known transient failures once after a cooldown."),
    institution: str = typer.Option("", "--institution", help="Subscription institution search text. Omit to use configured institution or prompt."),
    login_timeout: int = typer.Option(900, "--login-timeout", help="Seconds to wait for manual SSO/2FA completion."),
    pdf_timeout: int = typer.Option(60, "--pdf-timeout", help="Seconds to wait for each candidate PDF navigation."),
    post_login_hold: int = typer.Option(0, "--post-login-hold", help="Seconds to keep the authorized article page open before PDF capture."),
    post_run_hold: int = typer.Option(0, "--post-run-hold", help="Seconds to keep the browser page open after capture or failure."),
    include_supplementary: bool = typer.Option(False, "--include-supplementary/--no-include-supplementary", help="Also download appendices or supplementary/supporting-information files when available."),
    target_verified: int = typer.Option(0, "--target-verified", help="Stop after this many verified PDFs. Zero disables early stop."),
    attempt_cache: str = typer.Option("", "--attempt-cache", help="JSONL attempt cache path. Defaults to attempts.jsonl in the run directory."),
    skip_attempted: bool = typer.Option(False, "--skip-attempted", help="Skip DOIs already present in the attempt cache."),
):
    """Download recent Environmental Science & Technology articles through ACS/browser."""
    from .acs_batch import ACSCloakBatchDownloader, fetch_est_records

    cfg = Config.load()
    institution = _resolve_subscription_institution(cfg, institution)
    institution_aliases = _configured_institution_aliases(cfg, institution)
    run_dir = Path(output) if output else Path("downloads") / f"est_{year}_{limit}" / f"acs_cloak_{datetime.now():%Y%m%d_%H%M%S}"
    console.print(f"[bold]Fetching EST metadata:[/bold] year={year}, limit={limit}")
    records = fetch_est_records(year=year, limit=limit, email=cfg.email)
    if not records:
        console.print("[red]No EST records found.[/red]")
        raise typer.Exit(1)

    console.print(f"[green]Found {len(records)} DOI records.[/green]")
    console.print(f"[bold]Output:[/bold] {run_dir}")
    console.print("[dim]If a browser window stops on SSO or 2FA, complete it there and leave the window open.[/dim]")

    downloader = ACSCloakBatchDownloader(
        cfg,
        institution_query=institution,
        institution_aliases=institution_aliases,
        login_timeout_sec=login_timeout,
        pdf_timeout_sec=pdf_timeout,
        post_login_hold_sec=post_login_hold,
        post_run_hold_sec=post_run_hold,
        include_supplementary=include_supplementary,
    )
    summary = downloader.run_records(
        records,
        run_dir,
        retry_failed=retry_failed,
        target_verified=target_verified or None,
        attempt_cache=attempt_cache or None,
        skip_attempted=skip_attempted,
    )
    _print_publisher_download_summary(summary)
    console.print(f"[dim]Attempt cache: {summary['attempt_cache']}[/dim]")
    if summary["missing"] or summary.get("unverified", 0):
        console.print("[yellow]Some items failed or were unverified; see the run manifest and diagnostics folders.[/yellow]")
        raise typer.Exit(2)


@app.command("publisher-batch")
def publisher_batch(
    file: Path = typer.Argument(help="UTF-8 DOI list, CSV or TSV file."),
    publisher: str = typer.Option("acs", "--publisher", "-p", help="Publisher profile key, e.g. acs, elsevier, wiley, or ieee."),
    output: str = typer.Option("", "--output", "-o", help="Run output directory."),
    browser_profile: str = typer.Option("", "--browser-profile", help="Override the persistent browser profile directory."),
    retry_failed: bool = typer.Option(True, "--retry/--no-retry", help="Retry known transient failures once after a cooldown."),
    institution: str = typer.Option("", "--institution", help="Subscription institution search text. Omit to use configured institution or prompt."),
    login_timeout: int = typer.Option(900, "--login-timeout", help="Seconds to wait for manual SSO/2FA completion."),
    pdf_timeout: int = typer.Option(60, "--pdf-timeout", help="Seconds to wait for each candidate PDF navigation."),
    carsi_portal_preauth: bool = typer.Option(False, "--carsi-portal-preauth/--no-carsi-portal-preauth", help="Open the CARSI resource portal first in the same visible browser profile."),
    include_supplementary: bool = typer.Option(False, "--include-supplementary/--no-include-supplementary", help="Also download appendices or supplementary/supporting-information files when available."),
    supplementary_only: bool = typer.Option(False, "--supplementary-only/--no-supplementary-only", help="Download supplementary/supporting files without first capturing the main PDF."),
    supplementary_fast: bool = typer.Option(False, "--supplementary-fast/--no-supplementary-fast", help="Use publisher-specific supplementary shortcuts and shorter attachment waits when available."),
    target_verified: int = typer.Option(0, "--target-verified", help="Stop after this many verified PDFs. Zero disables early stop."),
    attempt_cache: str = typer.Option("", "--attempt-cache", help="JSONL attempt cache path. Defaults to attempts.jsonl in the run directory."),
    skip_attempted: bool = typer.Option(False, "--skip-attempted", help="Skip DOIs already present in the attempt cache."),
    broker: bool = typer.Option(True, "--broker/--no-broker", help="Use the long-lived publisher session broker by default."),
    broker_ttl: int = typer.Option(259200, "--broker-ttl", help="Seconds to keep an auto-started broker alive."),
    detach: bool = typer.Option(False, "--detach", help="Submit to the long-lived broker and return immediately."),
    browser_backend: str = typer.Option("", "--browser-backend", help="Browser backend: patchright, cloakbrowser, camoufox, ego-lite."),
    browser_headless: bool = typer.Option(False, "--browser-headless", help="Run the browser headless (institutional SSO needs a visible window)."),
    ego_lite_cdp_url: str = typer.Option("", "--ego-lite-cdp-url", help="ego lite CDP endpoint, e.g. http://127.0.0.1:9351."),
    ego_lite_executable: str = typer.Option("", "--ego-lite-executable", help="ego lite executable for optional auto-launch."),
):
    """Download a DOI list through a named publisher profile and browser."""
    from .publisher_batch import PublisherBatchDownloader
    from .publisher_profiles import get_publisher_profile

    if not file.exists():
        console.print(f"[red]File not found: {file}[/red]")
        raise typer.Exit(1)

    records = _read_paper_records(file)
    if not records:
        console.print("[yellow]No DOIs found in file.[/yellow]")
        raise typer.Exit(0)

    try:
        profile = get_publisher_profile(publisher)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    cfg = Config.load()
    if browser_profile:
        cfg.chrome_profile_dir = browser_profile
    _apply_browser_flags(
        cfg,
        browser_backend=browser_backend,
        browser_headless=browser_headless,
        ego_lite_cdp_url=ego_lite_cdp_url,
        ego_lite_executable=ego_lite_executable,
    )
    include_supplementary = bool(include_supplementary or supplementary_only)
    carsi_portal_preauth = _normalize_carsi_portal_preauth(
        profile=profile,
        supplementary_only=supplementary_only,
        carsi_portal_preauth=carsi_portal_preauth,
    )
    if supplementary_only and not institution.strip():
        institution = _configured_subscription_institution(cfg)
    else:
        institution = _resolve_subscription_institution(cfg, institution)
    institution_aliases = _configured_institution_aliases(cfg, institution)
    profile_key = publisher.strip().lower().replace(" ", "-")
    run_dir = Path(output) if output else Path("downloads") / f"{profile_key}_{len(records)}" / f"cloak_{datetime.now():%Y%m%d_%H%M%S}"
    console.print(f"[bold]Publisher profile:[/bold] {profile.name}")
    console.print(f"[bold]Found {len(records)} DOI records.[/bold]")
    console.print(f"[bold]Output:[/bold] {run_dir}")
    console.print(f"[bold]Browser profile:[/bold] {cfg.chrome_profile_dir}")
    if supplementary_only:
        console.print("[bold]Supplementary mode:[/bold] attachments only; primary PDF capture is skipped.")
    console.print("[dim]If a browser window stops on SSO or 2FA, complete it there and leave the window open.[/dim]")

    broker_publisher = _broker_key_for_profile(profile, publisher)
    if detach and not broker:
        console.print("[red]--detach requires the long-lived session broker. Remove --no-broker.[/red]")
        raise typer.Exit(1)
    if broker:
        from . import session_broker

        if _ensure_session_broker(
            broker_publisher=broker_publisher,
            cfg=cfg,
            institution=institution,
            broker_ttl=broker_ttl,
        ):
            console.print(f"[bold]Session broker:[/bold] running ({broker_publisher})")
            if detach:
                job = _enqueue_papers_job(
                    profile=profile,
                    broker_publisher=broker_publisher,
                    records=records,
                    run_dir=run_dir,
                    cfg=cfg,
                    institution=institution,
                    institution_aliases=institution_aliases,
                    login_timeout=login_timeout,
                    pdf_timeout=pdf_timeout,
                    post_login_hold=0,
                    post_run_hold=0,
                    carsi_portal_preauth=carsi_portal_preauth,
                    include_supplementary=include_supplementary,
                    supplementary_only=supplementary_only,
                    supplementary_fast=supplementary_fast,
                    command=" ".join(sys.argv),
                    retry_failed=retry_failed,
                    target_verified=target_verified,
                    attempt_cache=attempt_cache,
                    skip_attempted=skip_attempted,
                )
                _print_job_submitted(job)
                return

            timeout_seconds = max(
                120,
                login_timeout
                + (login_timeout if carsi_portal_preauth else 0)
                + len(records) * (pdf_timeout + 60),
            )
            summary = session_broker.submit_broker_job(
                publisher=broker_publisher,
                records=_record_payload(records),
                output_dir=str(run_dir),
                institution=institution,
                institution_aliases=list(institution_aliases),
                login_timeout=login_timeout,
                pdf_timeout=pdf_timeout,
                post_login_hold=0,
                post_run_hold=0,
                carsi_portal_preauth=carsi_portal_preauth,
                include_supplementary=include_supplementary,
                supplementary_only=supplementary_only,
                supplementary_fast=supplementary_fast,
                retry_failed=retry_failed,
                target_verified=target_verified or None,
                attempt_cache=attempt_cache,
                skip_attempted=skip_attempted,
                timeout_seconds=timeout_seconds,
            )
            _print_publisher_download_summary(summary, supplementary_only=supplementary_only)
            if summary.get("attempt_cache"):
                console.print(f"[dim]Attempt cache: {summary['attempt_cache']}[/dim]")
            if summary["missing"] or summary.get("unverified", 0):
                console.print("[yellow]Some items failed or were unverified; see the run manifest and diagnostics folders.[/yellow]")
                raise typer.Exit(2)
            return
        console.print("[yellow]Session broker did not start; falling back to one-shot browser workflow.[/yellow]")

    downloader = PublisherBatchDownloader(
        cfg,
        profile=profile,
        institution_query=institution,
        institution_aliases=institution_aliases,
        login_timeout_sec=login_timeout,
        pdf_timeout_sec=pdf_timeout,
        carsi_portal_preauth=carsi_portal_preauth,
        include_supplementary=include_supplementary,
        supplementary_only=supplementary_only,
        supplementary_fast=supplementary_fast,
    )
    summary = downloader.run_records(
        records,
        run_dir,
        retry_failed=retry_failed,
        target_verified=target_verified or None,
        attempt_cache=attempt_cache or None,
        skip_attempted=skip_attempted,
    )
    _print_publisher_download_summary(summary, supplementary_only=supplementary_only)
    console.print(f"[dim]Attempt cache: {summary['attempt_cache']}[/dim]")
    if summary["missing"] or summary.get("unverified", 0):
        console.print("[yellow]Some items failed or were unverified; see the run manifest and diagnostics folders.[/yellow]")
        raise typer.Exit(2)


@app.command("papers")
def papers(
    file: Path = typer.Argument(help="UTF-8 DOI list, CSV or TSV file."),
    publisher: str = typer.Option("auto", "--publisher", "-p", help="Publisher profile, or 'auto' to infer from DOI prefixes."),
    output: str = typer.Option("", "--output", "-o", help="Run output directory."),
    browser_profile: str = typer.Option("", "--browser-profile", help="Override the persistent browser profile directory."),
    institution: str = typer.Option("", "--institution", help="Subscription institution search text. Omit to use configured institution or prompt."),
    login_timeout: int = typer.Option(900, "--login-timeout", help="Seconds to wait for manual SSO/CAPTCHA completion."),
    pdf_timeout: int = typer.Option(90, "--pdf-timeout", help="Seconds to wait for each PDF navigation."),
    post_login_hold: int = typer.Option(0, "--post-login-hold", help="Seconds to keep the authorized article page open before PDF capture."),
    post_run_hold: int = typer.Option(0, "--post-run-hold", help="Seconds to keep the browser page open after capture or failure."),
    carsi_portal_preauth: bool = typer.Option(False, "--carsi-portal-preauth/--no-carsi-portal-preauth", help="Open the CARSI resource portal first in the same visible browser profile."),
    include_supplementary: bool = typer.Option(False, "--include-supplementary/--no-include-supplementary", help="Also download appendices or supplementary/supporting-information files when available."),
    supplementary_only: bool = typer.Option(False, "--supplementary-only/--no-supplementary-only", help="Download supplementary/supporting files without first capturing the main PDF."),
    supplementary_fast: bool = typer.Option(False, "--supplementary-fast/--no-supplementary-fast", help="Use publisher-specific supplementary shortcuts and shorter attachment waits when available."),
    retry_failed: bool = typer.Option(True, "--retry/--no-retry", help="Retry known transient failures once after a cooldown."),
    concurrency: int = typer.Option(1, "--concurrency", "-j", min=1, max=4, help="Parallel browser workers. Use 2 for ScienceDirect; higher values may trigger publisher checks."),
    broker: bool = typer.Option(True, "--broker/--no-broker", help="Use the long-lived publisher session broker by default."),
    broker_ttl: int = typer.Option(259200, "--broker-ttl", help="Seconds to keep an auto-started broker alive."),
    detach: bool = typer.Option(False, "--detach", help="Submit to the long-lived broker and return immediately."),
    browser_backend: str = typer.Option("", "--browser-backend", help="Browser backend: patchright, cloakbrowser, camoufox, ego-lite."),
    browser_headless: bool = typer.Option(False, "--browser-headless", help="Run the browser headless (institutional SSO needs a visible window)."),
    ego_lite_cdp_url: str = typer.Option("", "--ego-lite-cdp-url", help="ego lite CDP endpoint, e.g. http://127.0.0.1:9351."),
    ego_lite_executable: str = typer.Option("", "--ego-lite-executable", help="ego lite executable for optional auto-launch."),
):
    """Recommended browser workflow for closed-access publisher PDFs."""
    from .publisher_batch import PublisherBatchDownloader

    if not file.exists():
        console.print(f"[red]File not found: {file}[/red]")
        raise typer.Exit(1)

    records = _read_paper_records(file)
    if not records:
        console.print("[yellow]No DOIs found in file.[/yellow]")
        raise typer.Exit(0)

    profile = _resolve_papers_profile(records, publisher)

    cfg = Config.load()
    if browser_profile:
        cfg.chrome_profile_dir = browser_profile
    _apply_browser_flags(
        cfg,
        browser_backend=browser_backend,
        browser_headless=browser_headless,
        ego_lite_cdp_url=ego_lite_cdp_url,
        ego_lite_executable=ego_lite_executable,
    )
    include_supplementary = bool(include_supplementary or supplementary_only)
    carsi_portal_preauth = _normalize_carsi_portal_preauth(
        profile=profile,
        supplementary_only=supplementary_only,
        carsi_portal_preauth=carsi_portal_preauth,
    )
    if supplementary_only and not institution.strip():
        institution = _configured_subscription_institution(cfg)
    else:
        institution = _resolve_subscription_institution(cfg, institution)
    institution_aliases = _configured_institution_aliases(cfg, institution)
    profile_key = profile.name.lower().replace(" ", "-")
    run_dir = Path(output) if output else Path("downloads") / f"papers_{profile_key}_{len(records)}" / f"browser_{datetime.now():%Y%m%d_%H%M%S}"

    console.print(f"[bold]Recommended route:[/bold] browser-based publisher workflow ({profile.name})")
    console.print("[dim]Complete SSO, 2FA, or CAPTCHA in the opened browser window; InstSci continues automatically.[/dim]")
    console.print(f"[bold]Found {len(records)} DOI records.[/bold]")
    console.print(f"[bold]Output:[/bold] {run_dir}")
    console.print(f"[bold]Browser profile:[/bold] {cfg.chrome_profile_dir}")
    if supplementary_only:
        console.print("[bold]Supplementary mode:[/bold] attachments only; primary PDF capture is skipped.")

    broker_publisher = _broker_key_for_profile(profile, publisher)
    if detach and not broker:
        console.print("[red]--detach requires the long-lived session broker. Remove --no-broker.[/red]")
        raise typer.Exit(1)
    if broker:
        from . import session_broker

        if _ensure_session_broker(
            broker_publisher=broker_publisher,
            cfg=cfg,
            institution=institution,
            broker_ttl=broker_ttl,
        ):
            console.print(f"[bold]Session broker:[/bold] running ({broker_publisher})")
            if detach:
                job = _enqueue_papers_job(
                    profile=profile,
                    broker_publisher=broker_publisher,
                    records=records,
                    run_dir=run_dir,
                    cfg=cfg,
                    institution=institution,
                    institution_aliases=institution_aliases,
                    login_timeout=login_timeout,
                    pdf_timeout=pdf_timeout,
                    post_login_hold=post_login_hold,
                    post_run_hold=post_run_hold,
                    carsi_portal_preauth=carsi_portal_preauth,
                    include_supplementary=include_supplementary,
                    supplementary_only=supplementary_only,
                    supplementary_fast=supplementary_fast,
                    command=" ".join(sys.argv),
                    retry_failed=retry_failed,
                )
                _print_job_submitted(job)
                return

            timeout_seconds = max(
                120,
                login_timeout + (login_timeout if carsi_portal_preauth else 0) + len(records) * (pdf_timeout + post_login_hold + post_run_hold + 60),
            )
            summary = session_broker.submit_broker_job(
                publisher=broker_publisher,
                records=_record_payload(records),
                output_dir=str(run_dir),
                institution=institution,
                institution_aliases=list(institution_aliases),
                login_timeout=login_timeout,
                pdf_timeout=pdf_timeout,
                post_login_hold=post_login_hold,
                post_run_hold=post_run_hold,
                carsi_portal_preauth=carsi_portal_preauth,
                include_supplementary=include_supplementary,
                supplementary_only=supplementary_only,
                supplementary_fast=supplementary_fast,
                retry_failed=retry_failed,
                timeout_seconds=timeout_seconds,
            )
            _print_publisher_download_summary(summary, supplementary_only=supplementary_only)
            if summary["missing"] or summary.get("unverified", 0):
                console.print("[yellow]Some items need manual CAPTCHA/login attention; rerun the same command after completing it.[/yellow]")
                raise typer.Exit(2)
            return
        console.print("[yellow]Session broker did not start; falling back to one-shot browser workflow.[/yellow]")

    downloader = PublisherBatchDownloader(
        cfg,
        profile=profile,
        institution_query=institution,
        institution_aliases=institution_aliases,
        login_timeout_sec=login_timeout,
        pdf_timeout_sec=pdf_timeout,
        post_login_hold_sec=post_login_hold,
        post_run_hold_sec=post_run_hold,
        carsi_portal_preauth=carsi_portal_preauth,
        include_supplementary=include_supplementary,
        supplementary_only=supplementary_only,
        supplementary_fast=supplementary_fast,
    )
    summary = downloader.run_records(
        records,
        run_dir,
        retry_failed=retry_failed,
        concurrency=concurrency,
    )
    _print_publisher_download_summary(summary, supplementary_only=supplementary_only)
    if summary["missing"] or summary.get("unverified", 0):
        console.print("[yellow]Some items need manual CAPTCHA/login attention; rerun the same command after completing it.[/yellow]")
        raise typer.Exit(2)


@jobs_app.command("list")
def jobs_list(
    limit: int = typer.Option(20, "--limit", "-n", min=1, help="Number of recent jobs to show."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of a table."),
):
    """List recent long-running InstSci jobs."""
    from . import job_store

    jobs = [job_store.refresh_job(job) for job in job_store.list_jobs(limit=limit)]
    if json_output:
        console.print(json.dumps(jobs, ensure_ascii=False, indent=2))
        return
    _print_jobs_table(jobs)


@jobs_app.command("status")
def jobs_status(
    job_id: str = typer.Argument("", help="Job id. Omit to show recent jobs."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of a table."),
):
    """Show one job status, or recent jobs when no id is given."""
    from . import job_store

    if not job_id:
        jobs = [job_store.refresh_job(job) for job in job_store.list_jobs(limit=20)]
        if json_output:
            console.print(json.dumps(jobs, ensure_ascii=False, indent=2))
        else:
            _print_jobs_table(jobs)
        return

    try:
        job = job_store.refresh_job(job_store.load_job(job_id))
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    if json_output:
        console.print(json.dumps(job, ensure_ascii=False, indent=2))
        return

    _print_jobs_table([job])
    summary = job.get("summary") or {}
    if summary:
        console.print(
            f"[dim]Summary:[/dim] success={summary.get('success', 0)} "
            f"unverified={summary.get('unverified', 0)} missing={summary.get('missing', 0)}"
        )
    if job.get("status") == "needs_attention":
        console.print(f"[yellow]Resume:[/yellow] instsci jobs resume {job['id']}")


@jobs_app.command("tail")
def jobs_tail(
    job_id: str = typer.Argument(help="Job id."),
    lines: int = typer.Option(40, "--lines", "-n", min=1, help="Number of log lines per file."),
):
    """Print the latest broker logs and partial summary for a job."""
    from . import job_store

    try:
        job = job_store.refresh_job(job_store.load_job(job_id))
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    output_dir = Path(str(job.get("output_dir") or ""))
    partial_path = output_dir / "primary" / "summary_partial.json"
    if partial_path.exists():
        partial = json.loads(partial_path.read_text(encoding="utf-8"))
        console.print(f"[bold]Partial results:[/bold] {len(partial)} records ({partial_path})")

    for path in job_store.broker_log_paths(str(job.get("broker_publisher") or job.get("publisher") or "")):
        tail = job_store.read_tail(path, lines=lines)
        if not tail:
            continue
        console.print(f"\n[bold]{path}[/bold]")
        for line in tail:
            console.print(line)


@jobs_app.command("resume")
def jobs_resume(
    job_id: str = typer.Argument(help="Job id to resume."),
    output: str = typer.Option("", "--output", "-o", help="Output directory for the resumed run."),
    broker_ttl: int = typer.Option(259200, "--broker-ttl", help="Seconds to keep an auto-started broker alive."),
    transient_only: bool = typer.Option(False, "--transient-only", help="Select only known timeout, network or temporary publisher failures."),
):
    """Submit a follow-up job for missing or unverified DOI records."""
    from . import job_store
    from .publisher_batch import PaperRecord
    from .publisher_profiles import get_publisher_profile

    try:
        job = job_store.refresh_job(job_store.load_job(job_id))
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    retry_payload = job_store.retry_records(job, transient_only=transient_only)
    if not retry_payload:
        console.print("[green]No records match the requested resume policy.[/green]")
        return

    broker_publisher = str(job.get("broker_publisher") or "").strip()
    if not broker_publisher:
        console.print("[red]Job is missing broker publisher metadata.[/red]")
        raise typer.Exit(1)

    cfg = Config.load()
    browser_profile = str(job.get("browser_profile") or "")
    if browser_profile:
        cfg.chrome_profile_dir = browser_profile
    institution = str(job.get("institution") or _configured_subscription_institution(cfg))
    if not institution:
        console.print("[red]Job has no institution metadata. Pass a new papers command with --institution.[/red]")
        raise typer.Exit(1)
    institution_aliases = tuple(job.get("institution_aliases") or _configured_institution_aliases(cfg, institution))

    if not _ensure_session_broker(
        broker_publisher=broker_publisher,
        cfg=cfg,
        institution=institution,
        broker_ttl=broker_ttl,
    ):
        console.print(f"[red]Session broker did not start: {broker_publisher}[/red]")
        raise typer.Exit(1)

    old_output = Path(str(job.get("output_dir") or "runs"))
    run_dir = Path(output) if output else old_output.with_name(f"{old_output.name}_resume_{datetime.now():%Y%m%d_%H%M%S}")
    records = [PaperRecord(**record) for record in retry_payload]
    profile = get_publisher_profile(broker_publisher)
    resumed = _enqueue_papers_job(
        profile=profile,
        broker_publisher=broker_publisher,
        records=records,
        run_dir=run_dir,
        cfg=cfg,
        institution=institution,
        institution_aliases=institution_aliases,
        login_timeout=int(job.get("login_timeout") or 900),
        pdf_timeout=int(job.get("pdf_timeout") or 90),
        post_login_hold=int(job.get("post_login_hold") or 0),
        post_run_hold=int(job.get("post_run_hold") or 0),
        carsi_portal_preauth=bool(job.get("carsi_portal_preauth")),
        include_supplementary=bool(job.get("include_supplementary")),
        supplementary_only=bool(job.get("supplementary_only")),
        supplementary_fast=bool(job.get("supplementary_fast")),
        command=f"instsci jobs resume {job_id}",
        parent_job_id=job_id,
        retry_failed=bool(job.get("retry_failed", True)),
        target_verified=int(job.get("target_verified") or 0),
        attempt_cache=str(job.get("attempt_cache") or ""),
        skip_attempted=False,
    )
    _print_job_submitted(resumed)


@jobs_app.command("cancel")
def jobs_cancel(job_id: str = typer.Argument(help="Queued job id to cancel.")):
    """Cancel a queued job record."""
    from . import job_store

    try:
        job = job_store.refresh_job(job_store.load_job(job_id), persist=False)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    status = str(job.get("status") or "")
    job = job_store.cancel_job(job)
    console.print(f"[green]Canceled job:[/green] {job['id']}")
    if status == "running":
        console.print("[yellow]The broker may already be processing this job. Use session-broker-stop if you need to stop the browser worker.[/yellow]")


@app.command("session-broker-status")
def session_broker_status(
    publisher: str = typer.Option("elsevier", "--publisher", "-p", help="Publisher broker key."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of a table."),
):
    """Show a long-lived publisher browser session broker."""
    from . import session_broker

    state = session_broker.load_broker_state(publisher)
    running = session_broker.broker_is_running(publisher)
    payload = {
        "publisher": publisher,
        "status": "running" if running else "stopped",
        "pid": state.get("pid", "") if state else "",
        "profile_dir": state.get("profile_dir", "") if state else "",
        "queue_dir": state.get("queue_dir", "") if state else "",
        "heartbeat_at": state.get("heartbeat_at", "") if state else "",
    }
    if json_output:
        console.print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    table = Table(title="InstSci Session Broker")
    table.add_column("Publisher")
    table.add_column("Status")
    table.add_column("PID")
    table.add_column("Profile", overflow="fold")
    table.add_column("Queue", overflow="fold")
    table.add_row(
        str(payload["publisher"]),
        str(payload["status"]),
        str(payload["pid"]),
        str(payload["profile_dir"]),
        str(payload["queue_dir"]),
    )
    console.print(table)


@app.command("session-broker-stop")
def session_broker_stop(
    publisher: str = typer.Option("elsevier", "--publisher", "-p", help="Publisher broker key."),
):
    """Ask a long-lived publisher broker to stop."""
    from . import session_broker

    session_broker.broker_stop_path(publisher).parent.mkdir(parents=True, exist_ok=True)
    session_broker.broker_stop_path(publisher).write_text("stop", encoding="utf-8")
    console.print(f"[green]Stop requested for broker:[/green] {publisher}")


@app.command("session-broker-run", hidden=True)
def session_broker_run(
    publisher: str = typer.Option(..., "--publisher", "-p"),
    browser_profile: str = typer.Option("", "--browser-profile"),
    institution: str = typer.Option("", "--institution"),
    ttl: int = typer.Option(259200, "--ttl"),
    browser_backend: str = typer.Option("", "--browser-backend"),
    browser_headless: bool = typer.Option(False, "--browser-headless"),
    ego_lite_cdp_url: str = typer.Option("", "--ego-lite-cdp-url"),
    ego_lite_executable: str = typer.Option("", "--ego-lite-executable"),
):
    """Run the long-lived broker loop. Internal command."""
    from .publisher_batch import PaperRecord, PublisherBatchDownloader
    from .publisher_profiles import get_publisher_profile
    from .session_broker import BrokerState, broker_dir, broker_stop_path, write_broker_state

    cfg = Config.load()
    if browser_profile:
        cfg.chrome_profile_dir = browser_profile
    if browser_backend:
        cfg.browser_backend = browser_backend
    if browser_headless:
        cfg.browser_headless = True
    if ego_lite_cdp_url:
        cfg.ego_lite_cdp_url = ego_lite_cdp_url
    if ego_lite_executable:
        cfg.ego_lite_executable = ego_lite_executable
    institution = institution.strip() or _configured_subscription_institution(cfg)
    if institution:
        institution = _resolve_subscription_institution(cfg, institution, prompt=False)
    institution_aliases = _configured_institution_aliases(cfg, institution)
    profile = get_publisher_profile(publisher)
    root = broker_dir(publisher)
    queue_dir = root / "queue"
    queue_dir.mkdir(parents=True, exist_ok=True)
    state = BrokerState(
        publisher=publisher,
        profile_dir=cfg.chrome_profile_dir,
        pid=os.getpid(),
        queue_dir=str(queue_dir),
        started_at=datetime.now().isoformat(timespec="seconds"),
        ttl_seconds=ttl,
        heartbeat_at=datetime.now().isoformat(timespec="seconds"),
    )
    write_broker_state(state)
    downloader = PublisherBatchDownloader(
        cfg,
        profile=profile,
        institution_query=institution,
        institution_aliases=institution_aliases,
        login_timeout_sec=900,
        pdf_timeout_sec=90,
    )
    context = downloader._launch_context()
    deadline = time.time() + max(1, ttl)
    try:
        while time.time() < deadline and not broker_stop_path(publisher).exists():
            state.heartbeat_at = datetime.now().isoformat(timespec="seconds")
            write_broker_state(state)
            jobs = sorted(queue_dir.glob("*.json"))
            for job_path in jobs:
                if job_path.name.endswith(".done.json"):
                    continue
                try:
                    job = json.loads(job_path.read_text(encoding="utf-8"))
                    job["started_at"] = job.get("started_at") or datetime.now().isoformat(timespec="seconds")
                    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
                    run_dir = Path(str(job["output_dir"]))
                    job_downloader = PublisherBatchDownloader(
                        cfg,
                        profile=profile,
                        institution_query=str(job.get("institution") or institution),
                        institution_aliases=tuple(job.get("institution_aliases") or institution_aliases),
                        login_timeout_sec=int(job.get("login_timeout") or 900),
                        pdf_timeout_sec=int(job.get("pdf_timeout") or 90),
                        post_login_hold_sec=int(job.get("post_login_hold") or 0),
                        post_run_hold_sec=int(job.get("post_run_hold") or 0),
                        carsi_portal_preauth=bool(job.get("carsi_portal_preauth")),
                        include_supplementary=bool(job.get("include_supplementary")),
                        supplementary_only=bool(job.get("supplementary_only")),
                        supplementary_fast=bool(job.get("supplementary_fast")),
                    )
                    records = [PaperRecord(**record) for record in job.get("records", [])]
                    summary = job_downloader.run_records_with_context(
                        context,
                        records,
                        run_dir,
                        retry_failed=bool(job.get("retry_failed", True)),
                        target_verified=int(job.get("target_verified") or 0) or None,
                        attempt_cache=str(job.get("attempt_cache") or "") or None,
                        skip_attempted=bool(job.get("skip_attempted")),
                    )
                    summary["broker"] = True
                    summary["job_id"] = job.get("id", "")
                    summary["browser_profile_dir"] = cfg.chrome_profile_dir
                    (run_dir / "summary.json").write_text(
                        json.dumps(summary, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    (queue_dir / f"{job['id']}.done.json").write_text(
                        json.dumps(summary, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except Exception as exc:
                    payload = {"count": 0, "success": 0, "missing": 1, "unverified": 0, "error": f"{type(exc).__name__}: {exc}"}
                    done_name = f"{job_path.stem}.done.json"
                    (queue_dir / done_name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                finally:
                    job_path.unlink(missing_ok=True)
            time.sleep(2)
    finally:
        try:
            context.close()
        except Exception:
            pass


@app.command("browser-doctor")
def browser_doctor(
    backend: str = typer.Option("", "--backend", help="Probe this backend instead of the configured one."),
    ego_lite_cdp_url: str = typer.Option("", "--ego-lite-cdp-url", help="Override the ego lite CDP endpoint."),
):
    """Report browser backend availability and ego-lite CDP status."""
    from . import browser_backend

    cfg = Config.load()
    if backend:
        cfg.browser_backend = backend
    if ego_lite_cdp_url:
        cfg.ego_lite_cdp_url = ego_lite_cdp_url
    info = browser_backend.browser_info(cfg)
    info["backends"] = {
        name: browser_backend.is_available(name, cfg) for name in browser_backend.BACKENDS
    }
    console.print(json.dumps(info, indent=2, ensure_ascii=False))


@app.command("session-doctor")
def session_doctor(
    publisher: str = typer.Option("", "--publisher", "-p", help="Publisher profile key to include publisher domains."),
    browser_profile: str = typer.Option("", "--browser-profile", help="Inspect one browser profile instead of known candidates."),
    output: str = typer.Option("", "--output", "-o", help="Optional JSON report path."),
):
    """Inspect local browser profiles for institution/publisher session presence."""
    from .profile_health import DEFAULT_SESSION_DOMAINS, candidate_profile_dirs, inspect_browser_profile
    from .publisher_profiles import get_publisher_profile

    cfg = Config.load()
    profile = None
    domains = list(DEFAULT_SESSION_DOMAINS)
    if publisher:
        try:
            profile = get_publisher_profile(publisher)
        except ValueError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(1) from exc
        domains.extend(profile.base_domains)
    domains = list(dict.fromkeys(domain for domain in domains if domain))

    profiles = [Path(browser_profile)] if browser_profile else candidate_profile_dirs(cfg, workspace=Path.cwd())
    reports = [inspect_browser_profile(path, domains) for path in profiles]

    table = Table(title="InstSci Browser Session Doctor")
    table.add_column("Profile", overflow="fold")
    table.add_column("Exists", width=8)
    table.add_column("Session Hosts", overflow="fold")
    table.add_column("Latest Expiry", overflow="fold")
    table.add_column("Notes", overflow="fold")
    for report in reports:
        present = []
        expiries = []
        seen_hosts: set[str] = set()
        for domain, info in report["domains"].items():
            latest = str(info.get("latest_expires_at") or "")
            if latest:
                expiries.append(f"{domain}: {latest}")
            for host in info.get("hosts", []):
                host_name = str(host.get("host") or "")
                if host_name in seen_hosts:
                    continue
                seen_hosts.add(host_name)
                count = int(host.get("cookie_count") or 0)
                if count:
                    session_count = int(host.get("session_cookie_count") or 0)
                    suffix = f", session={session_count}" if session_count else ""
                    present.append(f"{host_name}({count}{suffix})")
        notes = report.get("error") or ("cookie DB missing" if report["exists"] and not report["cookies_db_exists"] else "")
        table.add_row(
            report["profile_dir"],
            "yes" if report["exists"] else "no",
            ", ".join(present) or "-",
            ", ".join(expiries) or "-",
            notes,
        )
    console.print(table)

    if output:
        output_path = Path(output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "publisher": profile.name if profile else "",
            "domains": domains,
            "reports": reports,
        }
        output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"[dim]Report: {output_path}[/dim]")


@app.command("publisher-doctor")
def publisher_doctor(
    publisher: str = typer.Option("all", "--publisher", "-p", help="Publisher profile key, or 'all'."),
    output: str = typer.Option("", "--output", "-o", help="Optional JSON report path."),
    probe_pdf: bool = typer.Option(True, "--probe-pdf/--no-probe-pdf", help="Probe PDF candidate URLs without saving files."),
    max_candidates: int = typer.Option(4, "--max-candidates", min=0, max=10, help="Maximum PDF candidates to probe per publisher."),
    timeout: int = typer.Option(20, "--timeout", min=3, max=120, help="Network timeout in seconds."),
):
    """HTTP preflight to verify reusable publisher PDF routes.

    Browser-backed InstSci workflows are authoritative for publisher PDF
    capability verdicts; this command only checks route templates and blockers.
    """
    from .publisher_access import verify_publishers
    from .publisher_profiles import list_publisher_profiles

    keys = list_publisher_profiles() if publisher.strip().lower() == "all" else [publisher.strip()]
    console.print(f"[bold]Verifying publisher access assets:[/bold] {', '.join(keys)}")
    console.print(
        "[yellow]HTTP preflight only:[/yellow] use the built-in browser workflow "
        "for final publisher PDF capability verdicts."
    )
    results = verify_publishers(
        keys,
        probe_pdf=probe_pdf,
        max_candidates=max_candidates,
        timeout=timeout,
    )

    table = Table(title="Publisher Access Verification")
    table.add_column("Publisher", width=18)
    table.add_column("Landing", width=8)
    table.add_column("PDF Links", width=9, justify="right")
    table.add_column("Observed", width=22)
    table.add_column("Final Host", overflow="fold")
    needs_attention = False
    for result in results:
        if result["landing_status"] == 404 or not result["pdf_candidates"]:
            needs_attention = True
        table.add_row(
            result["profile_key"],
            str(result["landing_status"]),
            str(len(result["pdf_candidates"])),
            result["observed_access"],
            urlparse(result["landing_url"]).hostname or result["landing_url"],
        )
    console.print(table)

    if output:
        output_path = Path(output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"[dim]Report: {output_path}[/dim]")

    if needs_attention:
        raise typer.Exit(2)


@app.command("identity-policy")
def identity_policy(
    output: str = typer.Option("", "--output", "-o", help="Optional JSON report path."),
):
    """Show the institutional identity routing policy for publisher PDFs."""
    from .publisher_access import load_institutional_identity_policy

    policy = load_institutional_identity_policy()
    console.print("[bold]InstSci Institutional Identity Policy[/bold]")
    console.print(f"Default mode: [cyan]{policy['default_mode']}[/cyan]")
    console.print(f"Default identity: [cyan]{policy['default_identity']}[/cyan]")
    required = "required" if policy["subscription_institution"]["required_for_closed_access"] else "optional"
    console.print(f"Subscription institution: [cyan]{required}[/cyan]")
    console.print(f"Preferred off-campus access: [cyan]{policy['preferred_off_campus_access']}[/cyan]")
    console.print(f"Final PDF verdict requires: [cyan]{policy['final_pdf_verdict_requires']}[/cyan]")

    table = Table(title="Identity Route Order")
    table.add_column("Order", width=5, justify="right")
    table.add_column("Identity", width=22)
    table.add_column("Role", overflow="fold")
    table.add_column("Global default", width=14)
    for index, identity_key in enumerate(policy["identity_order"], 1):
        section_key = "webvpn" if identity_key == "webvpn_broker" else identity_key
        identity = policy["identities"].get(section_key, {})
        table.add_row(
            str(index),
            identity_key,
            str(identity.get("recommended_role", "")).replace("_", " "),
            "yes" if identity.get("global_default") else "no",
        )
    console.print(table)

    webvpn = policy["identities"]["webvpn"]
    console.print(
        "[yellow]WebVPN is optional:[/yellow] "
        f"{webvpn['persistence_limits']['cookie_store']['notes']}"
    )
    console.print(
        "[yellow]Use visible browser:[/yellow] "
        "keep the same live context for SSO, CAPTCHA, Cloudflare, and PDF-token flows."
    )

    if output:
        output_path = Path(output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(policy, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"[dim]Report: {output_path}[/dim]")


@app.command()
def search(
    query: str = typer.Argument(help="Search query."),
    limit: int = typer.Option(10, "--limit", "-n", help="Maximum results."),
    year: str = typer.Option("", "--year", "-y", help="Year range, e.g., '2020-2024' or '2020-'."),
    do_fetch: bool = typer.Option(False, "--fetch", help="Also fetch full text for results with DOIs."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging."),
):
    """Search for papers via Semantic Scholar."""
    _setup_logging(verbose)

    console.print(f"[bold]Searching:[/bold] {query}")
    results = semantic_scholar.search(query, limit=limit, year_range=year or None)

    if not results:
        console.print("[yellow]No results found.[/yellow]")
        raise typer.Exit(0)

    # Display results in a table
    table = Table(title=f"Search Results ({len(results)})")
    table.add_column("#", style="dim", width=3)
    table.add_column("Year", width=5)
    table.add_column("Title", max_width=60)
    table.add_column("Authors", max_width=30)
    table.add_column("DOI", max_width=25)
    table.add_column("Cites", width=5, justify="right")

    for i, r in enumerate(results, 1):
        authors_str = ", ".join(r.authors[:3])
        if len(r.authors) > 3:
            authors_str += " et al."
        table.add_row(
            str(i),
            str(r.year or ""),
            r.title[:60],
            authors_str[:30],
            r.doi[:25] if r.doi else r.arxiv_id[:25] if r.arxiv_id else "",
            str(r.citation_count),
        )

    console.print(table)

    # Optionally fetch full texts
    if do_fetch:
        fetchable = [r for r in results if r.doi or r.arxiv_id]
        if fetchable:
            console.print(f"\n[bold]Fetching {len(fetchable)} papers...[/bold]")
            config = Config.load()
            fetcher = PaperFetcher(config)
            try:
                for r in fetchable:
                    identifier = r.doi or f"arxiv:{r.arxiv_id}"
                    console.print(f"  Fetching: {identifier}")
                    try:
                        paper = fetcher.fetch(identifier)
                        status = "[green]OK[/green]" if paper.full_text else "[yellow]No text[/yellow]"
                        console.print(f"    {status}")
                    except Exception as e:
                        console.print(f"    [red]Error: {e}[/red]")
            finally:
                fetcher.close()


@app.command()
def cache(
    action: str = typer.Argument(help="Action: 'clear' to remove cached results."),
):
    """Manage the paper cache."""
    if action == "clear":
        config = Config.load()
        fetcher = PaperFetcher(config)
        fetcher.clear_cache()
        console.print("[green]Cache cleared.[/green]")
    else:
        console.print(f"[red]Unknown action: {action}. Use 'clear'.[/red]")
        raise typer.Exit(1)


@app.command()
def schools(
    query: str = typer.Argument("", help="Search query (name, province, or host). Omit to list all."),
):
    """List or search supported universities."""
    if query:
        results = search_schools(query)
    else:
        results = list_schools()

    if not results:
        console.print(f"[yellow]No schools found matching '{query}'.[/yellow]")
        raise typer.Exit(0)

    table = Table(title=f"Supported Schools ({len(results)})")
    table.add_column("#", style="dim", width=4)
    table.add_column("Province", width=10)
    table.add_column("School", max_width=25)
    table.add_column("Type", width=12)
    table.add_column("Host", max_width=40)
    table.add_column("Custom Key", width=5, justify="center")

    from .schools import WEBVPN_DEFAULT_KEY
    for i, s in enumerate(results, 1):
        has_custom = "Y" if s.key != WEBVPN_DEFAULT_KEY else ""
        type_label = {
            "webvpn": "CampusPortal",
            "easyconnect": "CampusConnector",
            "atrust": "CampusConnector",
            "ezproxy": "LibraryPortal",
        }.get(s.school_type, s.school_type)
        table.add_row(str(i), s.province, s.name, type_label, s.host, has_custom)

    console.print(table)


@app.command()
def config_cmd(
    show: bool = typer.Option(True, "--show", help="Show current config."),
    set_email: str = typer.Option("", "--email", help="Set email for Unpaywall API."),
    set_output: str = typer.Option("", "--output-dir", help="Set default output directory."),
    set_access_url: str = typer.Option("", "--access-url", help="Set institutional access gateway URL."),
    set_webvpn_url: str = typer.Option("", "--webvpn-url", help="Legacy gateway URL option.", hidden=True),
    set_school: str = typer.Option("", "--school", help="Set school (use 'instsci schools' to list)."),
    set_institution_cn: str = typer.Option("", "--institution-cn", "--school-cn", help="Set institution Chinese/local name for publisher login matching."),
    set_institution_en: str = typer.Option("", "--institution-en", "--school-en", help="Set institution English name for publisher login matching."),
    set_connector_url: str = typer.Option("", "--connector-url", help="Set local SOCKS5 connector URL for EasyConnect."),
    set_proxy_url: str = typer.Option("", "--proxy-url", help="Legacy local connector URL option.", hidden=True),
    set_elsevier_key: str = typer.Option("", "--elsevier-api-key", help="Set Elsevier API key."),
    set_elsevier_token: str = typer.Option("", "--elsevier-inst-token", help="Set Elsevier institutional token."),
    set_federated_enable: bool = typer.Option(False, "--federated-enable", help="Enable federated institutional auth."),
    set_federated_disable: bool = typer.Option(False, "--federated-disable", help="Disable federated institutional auth."),
    set_federated_school: str = typer.Option("", "--federated-school", help="Set school name for federated login."),
    set_carsi_enable: bool = typer.Option(False, "--carsi-enable", help="Legacy federated auth option.", hidden=True),
    set_carsi_disable: bool = typer.Option(False, "--carsi-disable", help="Legacy federated auth option.", hidden=True),
    set_carsi_school: str = typer.Option("", "--carsi-school", help="Legacy federated school option.", hidden=True),
):
    """View or update configuration."""
    cfg = Config.load()
    changed = False

    if set_email:
        cfg.email = set_email
        changed = True
        console.print(f"[green]Email set to: {set_email}[/green]")

    if set_output:
        cfg.output_dir = set_output
        changed = True
        console.print(f"[green]Output dir set to: {set_output}[/green]")

    access_url = set_access_url or set_webvpn_url
    if access_url:
        cfg.webvpn_base_url = access_url.rstrip("/")
        changed = True
        console.print(f"[green]Institutional access URL set to: {access_url}[/green]")

    if set_school:
        try:
            entry = _apply_school_config(cfg, set_school)
            changed = True
            type_label = _school_type_label(entry.school_type)
            console.print(f"[green]School set to: {entry.name} ({type_label}, {entry.host})[/green]")
            if entry.school_type == "easyconnect":
                console.print("[yellow]This school uses a local campus connector. Please:[/yellow]")
                console.print("  1. Connect via zju-connect: [cyan]zju-connect -server {0}[/cyan]".format(entry.host))
                console.print("  2. Set connector: [cyan]instsci config-cmd --connector-url socks5://127.0.0.1:1080[/cyan]")
        except ValueError as e:
            console.print(f"[red]{e}[/red]")
            raise typer.Exit(1)

    if set_institution_cn:
        cfg.institution_name_zh = set_institution_cn
        if not cfg.carsi_idp_name:
            cfg.carsi_idp_name = set_institution_cn
        cfg.carsi_enabled = True
        changed = True
        console.print(f"[green]Institution Chinese/local name set to: {set_institution_cn}[/green]")

    if set_institution_en:
        cfg.institution_name_en = set_institution_en
        if not cfg.carsi_idp_name:
            cfg.carsi_idp_name = set_institution_en
        cfg.carsi_enabled = True
        changed = True
        console.print(f"[green]Institution English name set to: {set_institution_en}[/green]")

    connector_url = set_connector_url or set_proxy_url
    if connector_url:
        cfg.proxy_url = connector_url
        changed = True
        console.print(f"[green]Connector URL set to: {connector_url}[/green]")

    if set_elsevier_key:
        cfg.elsevier_api_key = set_elsevier_key
        changed = True
        console.print("[green]Elsevier API key saved.[/green]")

    if set_elsevier_token:
        cfg.elsevier_inst_token = set_elsevier_token
        changed = True
        console.print("[green]Elsevier institutional token saved.[/green]")

    federated_enable = set_federated_enable or set_carsi_enable
    federated_disable = set_federated_disable or set_carsi_disable
    federated_school = set_federated_school or set_carsi_school

    if federated_enable:
        cfg.carsi_enabled = True
        changed = True
        console.print("[green]Federated institutional auth enabled.[/green]")

    if federated_disable:
        cfg.carsi_enabled = False
        changed = True
        console.print("[yellow]Federated institutional auth disabled.[/yellow]")

    if federated_school:
        cfg.carsi_idp_name = federated_school
        changed = True
        console.print(f"[green]Federated login school set to: {federated_school}[/green]")

    if changed:
        cfg.save()

    has_setter = any([set_email, set_output, set_access_url, set_webvpn_url, set_school,
                      set_institution_cn, set_institution_en,
                      set_connector_url, set_proxy_url,
                       set_elsevier_key, set_elsevier_token,
                       set_federated_enable, set_federated_disable, set_federated_school,
                       set_carsi_enable, set_carsi_disable, set_carsi_school])
    if show and not has_setter:
        # Determine school type
        try:
            from .schools import get_school as _get_school
            school_entry = _get_school(cfg.school)
            school_type = school_entry.school_type
        except ValueError:
            school_type = "unknown"

        console.print("[bold]Current configuration:[/bold]")
        console.print(f"  School:            {cfg.school} ({school_type})")
        console.print(f"  Access URL:        {_access_url(cfg)}")
        console.print(f"  Connector URL:     {cfg.proxy_url or '(not set)'}")
        console.print(f"  Email:             {cfg.email}")
        console.print(f"  Elsevier API key:  {'****' if cfg.elsevier_api_key else '(not set)'}")
        console.print(f"  Elsevier inst tok: {'****' if cfg.elsevier_inst_token else '(not set)'}")
        console.print(f"  Federated login:   {'Yes' if cfg.carsi_enabled else 'No'}")
        console.print(f"  Federated school:  {cfg.carsi_idp_name or '(not set)'}")
        console.print(f"  Institution EN:    {cfg.institution_name_en or '(not set)'}")
        console.print(f"  Institution CN:    {cfg.institution_name_zh or '(not set)'}")
        console.print(f"  Output dir:        {cfg.output_dir}")
        console.print(f"  Cache dir:         {cfg.cache_dir}")
        console.print(f"  Cookie path:       {cfg.cookie_path}")


def _run_federated_login(
    publisher: str,
    url: str,
    force: bool,
    verbose: bool,
) -> None:
    """Run the federated institutional login flow."""
    _setup_logging(verbose)
    config = Config.load()

    if not config.carsi_enabled:
        console.print("[red]Federated login is not enabled. Run: instsci config-cmd --federated-enable --federated-school \"你的学校名\"[/red]")
        raise typer.Exit(1)

    if not config.carsi_idp_name:
        console.print("[red]Federated login school not set. Run: instsci config-cmd --federated-school \"你的学校名\"[/red]")
        raise typer.Exit(1)

    if not publisher and url:
        from .carsi import detect_publisher
        publisher = detect_publisher(url) or ""

    if not publisher:
        console.print("[yellow]Available publishers:[/yellow]")
        console.print("  sciencedirect, springer, wiley, ieee, tandfonline, nature")
        publisher = typer.prompt("Enter publisher name")

    from .carsi import CARSIClient
    carsi = CARSIClient(config)
    try:
        console.print(f"[bold]Federated login for: {publisher}[/bold]")
        console.print(f"[dim]School: {config.carsi_idp_name}[/dim]")
        if carsi.login(publisher, force=force):
            console.print("[green]Federated access session established![/green]")
        else:
            console.print("[red]Federated login failed.[/red]")
            raise typer.Exit(1)
    finally:
        carsi.close()


@app.command("federated-login")
def federated_login(
    publisher: str = typer.Option("", "--publisher", "-p", help="Publisher (sciencedirect, springer, wiley, ieee, tandfonline, nature). Omit to pick from article URL."),
    url: str = typer.Option("", "--url", "-u", help="Article URL to auto-detect publisher."),
    force: bool = typer.Option(False, "--force", "-f", help="Force re-login."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging."),
):
    """Authenticate via federated institutional login."""
    _run_federated_login(publisher, url, force, verbose)


@app.command("carsi-login", hidden=True)
def carsi_login(
    publisher: str = typer.Option("", "--publisher", "-p", help="Publisher (sciencedirect, springer, wiley, ieee, tandfonline, nature). Omit to pick from article URL."),
    url: str = typer.Option("", "--url", "-u", help="Article URL to auto-detect publisher."),
    force: bool = typer.Option(False, "--force", "-f", help="Force re-login."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging."),
):
    """Legacy alias for federated-login."""
    _run_federated_login(publisher, url, force, verbose)


@app.command()
def elsevier_setup(
    api_key: str = typer.Option("", "--api-key", help="Global Elsevier API key saved in the InstSci config."),
    inst_token: str = typer.Option("", "--inst-token", help="Global Elsevier institutional token, if your library provides one."),
    validate: bool = typer.Option(False, "--validate", help="Validate the saved global Elsevier API configuration."),
    test_doi: str = typer.Option(
        "10.1016/j.watres.2024.121507",
        "--test-doi",
        help="Validation-only Elsevier DOI. This does not bind the config to one article.",
    ),
):
    """Save the global Elsevier API config for ScienceDirect XML/object-eid PDF download.

    Get a free key at: https://dev.elsevier.com/
    """
    cfg = Config.load()

    if api_key:
        cfg.elsevier_api_key = api_key
        cfg.save()
        console.print("[green]Global Elsevier API key saved.[/green]")

    if inst_token:
        cfg.elsevier_inst_token = inst_token
        cfg.save()
        console.print("[green]Global Elsevier institutional token saved.[/green]")

    key = cfg.elsevier_api_key
    if not key:
        console.print("[yellow]No Elsevier API key configured.[/yellow]")
        console.print()
        console.print("Configure the project-wide Elsevier API key before testing ScienceDirect API retrieval:")
        console.print("  1. Go to [cyan]https://dev.elsevier.com/[/cyan]")
        console.print("  2. Register or sign in")
        console.print("  3. My API Key / API Key Settings -> create an API key")
        console.print("  4. If prompted, choose ScienceDirect / Article Retrieval permissions")
        console.print("  5. Run once: [cyan]instsci elsevier-setup --api-key YOUR_KEY --validate[/cyan]")
        console.print()
        console.print("Institutional token is optional and should be configured only if your library provides it:")
        console.print("  [cyan]instsci elsevier-setup --api-key KEY --inst-token TOKEN[/cyan]")
        raise typer.Exit(1 if validate else 0)

    if validate:
        from .sources import elsevier_api

        console.print("[bold]Validating global Elsevier XML/object-eid PDF retrieval...[/bold]")
        if cfg.proxy_url:
            console.print("[dim]Route order: direct first, configured connector fallback.[/dim]")
        else:
            console.print("[dim]Route order: direct route.[/dim]")
        console.print(f"[dim]Validation DOI only: {test_doi}[/dim]")

        data = elsevier_api.fetch_fulltext(
            test_doi,
            api_key=key,
            inst_token=cfg.elsevier_inst_token,
            proxy_url=cfg.proxy_url,
        )
        if not data:
            console.print("[red]XML retrieval failed.[/red]")
            console.print(
                "[yellow]Check that the API key is valid and that api.elsevier.com "
                "uses your campus, library VPN, rule VPN, or institutional exit.[/yellow]"
            )
            raise typer.Exit(2)

        eids = data.get("pdf_eids", [])
        route = data.get("api_route", "")
        console.print(f"[green]XML retrieval: OK[/green] route={route or 'unknown'}")
        console.print(f"  Title: {data.get('title') or '(unknown)'}")
        console.print(f"  MAIN PDF object EIDs: {len(eids)}")
        if not eids:
            console.print("[red]No MAIN PDF object EID found in XML.[/red]")
            raise typer.Exit(2)

        pdf = elsevier_api.fetch_pdf(
            test_doi,
            api_key=key,
            inst_token=cfg.elsevier_inst_token,
            proxy_url=cfg.proxy_url,
            pdf_eids=eids,
            preferred_route=route,
        )
        if not pdf:
            console.print("[red]Object PDF retrieval failed.[/red]")
            console.print(
                "[yellow]If XML worked but object/eid failed, the current route is usually "
                "not entitled for this closed-access PDF. Prefer direct campus/rule VPN "
                "routing before configured connector fallback.[/yellow]"
            )
            raise typer.Exit(2)

        console.print(f"[green]Object PDF retrieval: OK ({len(pdf)} bytes)[/green]")

    console.print()
    console.print(f"  API Key:        {_mask_secret(key)}")
    console.print(f"  Inst Token:     {'****' if cfg.elsevier_inst_token else '(not set)'}")


if __name__ == "__main__":
    app()
