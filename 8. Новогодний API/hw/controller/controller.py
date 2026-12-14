"""Контроллер новогоднего API по СПЕЦИФИКАЦИЯ.md.

Раз в пару секунд:
  * Ball и Star без status.ready получают ready=true;
  * Garland держит ровно spec.count шариков, имена <гирлянда>-<i> с нуля;
  * Tree вешает spec.garlands гирлянд и, если spec.star, одну звезду.

Детей ищем по лейблам из спецификации. ownerReferences нужен сборщику мусора.
Повтор прохода ничего не меняет.
"""
import os
import time

from kubernetes import client, config

GROUP = "newyear.example.com"
VERSION = "v1"
NAMESPACE = os.environ.get("NAMESPACE", "newyear")
INTERVAL = int(os.environ.get("INTERVAL", "2"))
GARLAND_LABEL = f"{GROUP}/garland"
TREE_LABEL = f"{GROUP}/tree"

api = None


def log(message):
    print(message, flush=True)


def list_named(plural):
    result = api.list_namespaced_custom_object(GROUP, VERSION, NAMESPACE, plural)
    return {item["metadata"]["name"]: item for item in result.get("items", [])}


def labels_of(obj):
    return (obj.get("metadata") or {}).get("labels") or {}


def with_label(items, key, value):
    return {name: obj for name, obj in items.items() if labels_of(obj).get(key) == value}


def owner_ref(parent):
    return {
        "apiVersion": f"{GROUP}/{VERSION}",
        "kind": parent["kind"],
        "name": parent["metadata"]["name"],
        "uid": parent["metadata"]["uid"],
        "controller": True,
        "blockOwnerDeletion": True,
    }


def owned_by(obj, uid):
    for ref in (obj.get("metadata") or {}).get("ownerReferences") or []:
        if ref.get("uid") == uid:
            return True
    return False


def deleting(obj):
    return bool((obj.get("metadata") or {}).get("deletionTimestamp"))


def spec_matches(current, desired):
    current = current or {}
    return all(current.get(key) == value for key, value in desired.items())


def kind_of(plural):
    return {"balls": "Ball", "stars": "Star", "garlands": "Garland", "trees": "Tree"}[plural]


def ensure(plural, name, spec, labels, owner, existing):
    """Создаёт объект. Если spec или лейблы разъехались — удаляет и создаёт заново.

    Роль из спецификации даёт create и delete, но не patch самого объекта.
    """
    current = existing.get(name)
    if current is not None:
        if not owned_by(current, owner["uid"]):
            log(f"пропускаю {plural}/{name}: имя занято не нашим объектом")
            return
        labels_ok = all(labels_of(current).get(key) == value for key, value in labels.items())
        if spec_matches(current.get("spec"), spec) and labels_ok:
            return
        delete(plural, name)
    body = {
        "apiVersion": f"{GROUP}/{VERSION}",
        "kind": kind_of(plural),
        "metadata": {
            "name": name,
            "namespace": NAMESPACE,
            "labels": labels,
            "ownerReferences": [owner],
        },
        "spec": spec,
    }
    for attempt in range(8):
        try:
            api.create_namespaced_custom_object(GROUP, VERSION, NAMESPACE, plural, body)
            log(f"создал {plural}/{name}")
            return
        except client.ApiException as error:
            if error.status != 409 or attempt == 7:
                raise
            time.sleep(0.25)


def delete(plural, name):
    try:
        api.delete_namespaced_custom_object(GROUP, VERSION, NAMESPACE, plural, name)
        log(f"удалил {plural}/{name}")
    except client.ApiException as error:
        if error.status != 404:
            raise


def set_status(plural, obj, status):
    current = obj.get("status") or {}
    if all(current.get(key) == value for key, value in status.items()):
        return
    api.patch_namespaced_custom_object_status(
        GROUP, VERSION, NAMESPACE, plural, obj["metadata"]["name"], {"status": status},
    )
    log(f"status {plural}/{obj['metadata']['name']} {status}")


def ball_size(size, color):
    """Ball не принимает золото меньше 20. Иначе гирлянда ёлки из примера (size 8, gold) не соберётся."""
    if color == "gold" and size < 20:
        return 20
    return size


def reconcile_tree(tree, garlands, stars):
    name = tree["metadata"]["name"]
    spec = tree["spec"]
    uid = tree["metadata"]["uid"]
    owner = owner_ref(tree)
    count = int(spec.get("garlands", 1))
    size = int(spec.get("garlandSize", 10))
    wanted = {}
    for index in range(count):
        wanted[f"{name}-garland-{index}"] = {
            "count": 5,
            "size": size,
            "colors": ["red", "gold", "blue"],
        }
    labels = {"app": "garland", TREE_LABEL: name}
    for garland_name, garland_spec in wanted.items():
        ensure("garlands", garland_name, garland_spec, labels, owner, garlands)
    for garland_name, garland in with_label(garlands, TREE_LABEL, name).items():
        if garland_name not in wanted and owned_by(garland, uid):
            delete("garlands", garland_name)

    star_name = f"{name}-star"
    if spec.get("star", True):
        star_size = min(60, max(10, int(spec["height"]) // 10))
        ensure(
            "stars", star_name,
            {"size": star_size, "color": "gold", "glow": True},
            {"app": "star", TREE_LABEL: name},
            owner, stars,
        )
    else:
        for star in with_label(stars, TREE_LABEL, name).values():
            if owned_by(star, uid):
                delete("stars", star["metadata"]["name"])


def reconcile_garland(garland, balls):
    name = garland["metadata"]["name"]
    spec = garland["spec"]
    uid = garland["metadata"]["uid"]
    colors = spec["colors"]
    count = int(spec["count"])
    size = int(spec["size"])
    owner = owner_ref(garland)
    labels = {"app": "ball", GARLAND_LABEL: name}
    wanted = {}
    for index in range(count):
        color = colors[index % len(colors)]
        wanted[f"{name}-{index}"] = {"size": ball_size(size, color), "color": color}
    for ball_name, ball_spec in wanted.items():
        ensure("balls", ball_name, ball_spec, labels, owner, balls)
    for ball_name, ball in with_label(balls, GARLAND_LABEL, name).items():
        if ball_name not in wanted and owned_by(ball, uid):
            delete("balls", ball_name)


def mark_ready():
    balls = list_named("balls")
    stars = list_named("stars")
    garlands = list_named("garlands")
    trees = list_named("trees")
    for ball in balls.values():
        if not deleting(ball):
            set_status("balls", ball, {"ready": True})
    for star in stars.values():
        if not deleting(star):
            set_status("stars", star, {"ready": True})
    balls = list_named("balls")
    stars = list_named("stars")
    for garland in garlands.values():
        if deleting(garland):
            continue
        name = garland["metadata"]["name"]
        owned = list(with_label(balls, GARLAND_LABEL, name).values())
        ready = (
            len(owned) == int(garland["spec"]["count"])
            and all((item.get("status") or {}).get("ready") is True for item in owned)
        )
        set_status("garlands", garland, {"balls": len(owned), "ready": ready})
    garlands = list_named("garlands")
    for tree in trees.values():
        if deleting(tree):
            continue
        name = tree["metadata"]["name"]
        spec = tree["spec"]
        owned = list(with_label(garlands, TREE_LABEL, name).values())
        star = next(iter(with_label(stars, TREE_LABEL, name).values()), None)
        want_star = spec.get("star", True)
        garlands_ready = (
            len(owned) == int(spec.get("garlands", 1))
            and all((item.get("status") or {}).get("ready") is True for item in owned)
        )
        star_ready = ((star or {}).get("status") or {}).get("ready") is True if want_star else star is None
        set_status("trees", tree, {
            "garlands": len(owned),
            "star": star is not None,
            "ready": garlands_ready and star_ready,
        })


def reconcile():
    trees = list_named("trees")
    garlands = list_named("garlands")
    stars = list_named("stars")
    for tree in trees.values():
        if not deleting(tree):
            reconcile_tree(tree, garlands, stars)
    garlands = list_named("garlands")
    balls = list_named("balls")
    for garland in garlands.values():
        if not deleting(garland):
            reconcile_garland(garland, balls)
    mark_ready()


def main():
    global api
    config.load_incluster_config()
    api = client.CustomObjectsApi()
    log(f"контроллер namespace={NAMESPACE} интервал={INTERVAL}s")
    while True:
        try:
            reconcile()
        except client.ApiException as error:
            log(f"ошибка API {error.status}: {error.reason}")
        except Exception as error:
            log(f"ошибка {type(error).__name__}: {error}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
