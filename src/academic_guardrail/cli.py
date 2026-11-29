"""CLI interface for academic-guardrail tool."""

import asyncio
import os
import sys
import webbrowser
from pathlib import Path
from typing import Optional

import click
from rich.console import Console
from rich.table import Table
from rich.text import Text

from academic_guardrail.core.models import RiskLevel
from academic_guardrail.core.reporter import ReportGenerator, write_static_report
from academic_guardrail.core.result_formatter import (
    citation_from_text,
    format_counts,
    format_diagnostic,
    format_result,
)
from academic_guardrail.core.service import AuditService

# Reconfigure stdout/stderr encoding for Windows terminals
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

console = Console(force_terminal=True)

@click.group()
def main():
    """🛡️ Academic Guardrail Agent CLI Tool"""
    pass


@main.command()
@click.argument('file_path', type=click.Path(exists=True))
@click.option('--output', '-o', type=click.Path(), help='报告路径（.html、.htm、.md）。Markdown 报告请放在参考文献目录外。')
@click.option('--refs-dir', '-r', type=click.Path(exists=True), help='包含参考文献 PDF/DOCX/TXT 原文的本地文件夹')
@click.option('--email', '-e', type=str, help='Crossref/OpenAlex Polite Pool 用户身份邮箱')
@click.option('--offline', is_flag=True, help='仅查询本地撤稿库和参考文件，禁用在线查询与嵌入模型')
@click.option('--open', '-b', 'open_browser', is_flag=True, help='审计完成后自动在系统浏览器中打开 HTML 报告')
def audit(file_path: str, output: str, refs_dir: Optional[str], email: Optional[str], open_browser: bool, offline: bool):
    """审计指定原稿 (.pdf, .docx, .md, .tex) 中的文献引用与断言."""
    console.print(f"[bold blue]🛡️ 开始审计原稿:[/bold blue] {file_path}")

    # Default output path if browser open option is selected without explicit output file
    if open_browser and not output:
        output = f"{os.path.splitext(file_path)[0]}_report.html"

    destination = Path(output).expanduser() if output else None
    if destination is not None:
        suffix = destination.suffix.lower()
        if suffix not in {".html", ".htm", ".md"}:
            raise click.BadParameter("报告需要 .html、.htm 或 .md 扩展名", param_hint="--output")
        resolved = destination.resolve()
        if destination.is_symlink() or resolved == Path(file_path).resolve():
            raise click.BadParameter("请选择独立的报告文件，避免覆盖输入原稿或符号链接", param_hint="--output")
        if suffix == ".md" and refs_dir and resolved.is_relative_to(Path(refs_dir).resolve()):
            raise click.BadParameter("参考目录中的 Markdown 会被作为原文读取，请把报告放在此目录外", param_hint="--output")

    async def _run_audit():
        service = AuditService(offline=offline, email=email)
        try:
            report = await service.audit_document(file_path, refs_dir=refs_dir)
            
            if report.total_citations == 0:
                console.print("[yellow]ℹ️ 未能在文件中找到文献引用标记或 GB/T 7714 格式。[/yellow]")

            console.print(format_counts(report), markup=False)
            for diagnostic in report.parse_diagnostics:
                console.print(format_diagnostic(diagnostic), markup=False, highlight=False)
            results = report.results

            # Display rich terminal table
            table = Table(title="🛡️ 学术引用审计明细表")
            table.add_column("引用ID", style="cyan")
            table.add_column("原始引用文本", style="white")
            table.add_column("风险等级", style="bold")
            table.add_column("审计判定说明", style="dim")

            for r in results:
                risk_color = "green" if r.risk_level == RiskLevel.PASS else ("blue" if r.risk_level == RiskLevel.NOTICE else ("yellow" if r.risk_level == RiskLevel.WARNING else "red"))
                table.add_row(
                    Text(f"{r.citation.id} / {r.claim.occurrence_id}" if r.claim else r.citation.id),
                    Text(r.citation.raw_text[:40] + "..."),
                    f"[{risk_color}]{r.risk_level.value}[/{risk_color}]",
                    Text(format_result(r))
                )

            console.print(table)
            console.print(f"\n[bold]结果等级汇总[/bold]: 结果条数: {report.total_citations} | [green]🟢 本次检查通过: {report.passed_count}[/green] | [blue]🔵 提示: {report.notice_count}[/blue] | [yellow]🟡 警告: {report.warning_count}[/yellow] | [red]🔴 高危: {report.danger_count}[/red]")

            if destination is not None:
                generator = ReportGenerator()
                html = destination.suffix.lower() in {".html", ".htm"}
                if html:
                    content = generator.generate_html(report)
                else:
                    content = generator.generate_markdown(report)
                try:
                    write_static_report(destination, content)
                except FileExistsError as exc:
                    raise click.ClickException(str(exc)) from exc
                console.print(f"[bold green]审查报告已成功输出至:[/bold green] {output}")

                if open_browser and html:
                    console.print("[bold cyan]🌐 正在自动调起浏览器展示审计报告...[/bold cyan]")
                    webbrowser.open(destination.resolve().as_uri())
        finally:
            await service.close()

    asyncio.run(_run_audit())


@main.command()
@click.argument('citation_or_doi', type=str)
@click.option('--email', '-e', type=str, help='Crossref/OpenAlex 用户身份邮箱')
@click.option('--offline', is_flag=True, help='仅查询本地撤稿库，不访问网络或模型')
@click.option('--detail', type=click.Choice(['compact', 'detailed', 'debug']), default='compact')
def verify(citation_or_doi: str, email: Optional[str], offline: bool, detail: str):
    """校验单条文献标题或 DOI；PASS 仅表示当前核验范围通过。"""
    async def run_verify():
        service = AuditService(offline=offline, email=email)
        try:
            result = await service.verify_reference(citation_from_text(citation_or_doi))
            console.print(format_result(result, detail), markup=False, highlight=False)
        finally:
            await service.close()

    asyncio.run(run_verify())


if __name__ == '__main__':
    main()
