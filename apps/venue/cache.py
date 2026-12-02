from django.core.cache import cache

FLOOR_VERSION_KEY = "floorsync:floor_version"
FLOOR_PLAN_TTL = 30
FLOOR_SNAPSHOT_TTL = 15


def get_floor_cache_version():
    """Return the current monotonic cache version for floor plan / snapshot entries."""
    version = cache.get(FLOOR_VERSION_KEY)
    if version is None:
        version = 1
        cache.set(FLOOR_VERSION_KEY, version, None)
    return version


def bump_floor_cache_version(*args, **kwargs):
    """Invalidate cached floor plans and snapshots by advancing the version key."""
    try:
        cache.incr(FLOOR_VERSION_KEY)
    except ValueError:
        cache.set(FLOOR_VERSION_KEY, 2, None)


def get_cached_published_floor_plan(loader):
    """Return the published FloorPlan (with venue), caching briefly to avoid repeated RTTs."""
    key = f"floorsync:fp:v{get_floor_cache_version()}"
    floor_plan = cache.get(key)
    if floor_plan is None:
        floor_plan = loader()
        # Re-read version in case loader() seeded new rows and bumped the version.
        key = f"floorsync:fp:v{get_floor_cache_version()}"
        cache.set(key, floor_plan, FLOOR_PLAN_TTL)
    return floor_plan


def get_cached_floor_snapshot(floor_plan, target_date, builder):
    """Return a cached floor snapshot for (floor_plan, target_date) for FLOOR_SNAPSHOT_TTL seconds."""
    key = f"floorsync:snap:v{get_floor_cache_version()}:{floor_plan.id}:{target_date.isoformat()}"
    snapshot = cache.get(key)
    if snapshot is None:
        snapshot = builder()
        key = f"floorsync:snap:v{get_floor_cache_version()}:{floor_plan.id}:{target_date.isoformat()}"
        cache.set(key, snapshot, FLOOR_SNAPSHOT_TTL)
    return snapshot
