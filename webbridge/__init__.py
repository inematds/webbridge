"""WebBridge: leitura da web com cache compartilhado entre agentes."""
import warnings

import urllib3  # noqa: F401  (registra os filtros dele antes, para o nosso valer)

# Aviso de SOCKS do urllib3, trazido pelo trafilatura; o WebBridge não usa proxy.
warnings.filterwarnings("ignore", message="SOCKS support in urllib3")

__version__ = "1.0.0"
