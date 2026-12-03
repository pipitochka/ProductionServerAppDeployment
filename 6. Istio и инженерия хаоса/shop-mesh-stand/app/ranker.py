"""ranker — «модель», которая ранжирует похожие товары.

  GET /rank?product=<id>   {"product": <id>, "ranked": [три id]} за 10–30 мс.
  GET /healthz             проверка готовности.
"""
from common import Handler, serve, work


class Ranker(Handler):
    def process(self, method, path):
        if method != "GET" or path != "/rank":
            return
        work(10, 30)
        product = self.query("product") or "1"
        base = int(product) if product.isdigit() else 1
        ranked = [(base - 1 + step * 7) % 20 + 1 for step in (1, 2, 3)]
        self.reply(200, {"product": product, "ranked": ranked})


if __name__ == "__main__":
    serve(Ranker)
