"""Overclockers connector: template search over a browser-fingerprinted request."""

from __future__ import annotations

from pricerecon.connectors.template_connector import TemplateConnector


class OverclockersConnector(TemplateConnector):
    """Overclockers.co.uk search connector."""

    template_name = "overclockers"
    connector_id_override = "overclockers"


__all__ = ["OverclockersConnector"]
