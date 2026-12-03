"""recommendations — блок «С этим товаром покупают».

  GET /recommendations?product=<id>   спрашивает ranker GET /rank?product=<id> и возвращает
                                      {"product": <id>, "recommendations": [три id товаров]};
                                      если ranker не ответил или ответил ошибкой — 502.
  GET /healthz                        проверка готовности.

Таймаут клиента при вызове ranker — UPSTREAM_TIMEOUT (10 с).
"""
import os

from common import Handler, serve

RANKER_URL = os.environ.get("RANKER_URL", "http://ranker:8080")


class Recommendations(Handler):
    def process(self, method, path):
        if method != "GET" or path != "/recommendations":
            return
        product_id = self.query("product") or "1"
        status, ranked = self.call("ranker", "GET", f"{RANKER_URL}/rank?product={product_id}")
        if status != 200 or not isinstance(ranked, dict):
            return self.reply(502, {"error": "ranker unavailable"})
        self.reply(200, {"product": product_id, "recommendations": ranked.get("ranked", [])[:3]})


if __name__ == "__main__":
    serve(Recommendations)
