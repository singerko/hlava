"""MCP servery – zdroje informácií pre chat hlavy (každý beží ako samostatný proces cez stdio).

Server sa pridá do REGISTRY v hlava_admin/core/tools.py; chat ho spustí pri prvej otázke,
ktorá ho potrebuje, a spojenie drží otvorené.
"""
