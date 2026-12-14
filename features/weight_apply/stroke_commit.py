
import traceback

from ...core.facade import CoreFacade
from . import session_display

STROKE_NOT_SAVED = "The stroke could not be saved and was discarded; details are in the system console"


def log_failure(where: str, exc: BaseException) -> None:
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip()
    CoreFacade.debug_log("feature_domains", f"{where} raised: {exc!r}\n{detail}")
    try:
        print(f"[SuperSkinPro] {where} failed: {exc!r}\n{detail}")
    except OSError:
        pass


def commit_stroke(facade, op=None, *, keep_state=False, display_follows=True) -> bool:
    obj_name = facade.get_obj().name
    try:
        if keep_state:
            facade.end_live_stroke(keep_state=True)
        else:
            facade.end_live_stroke()
    except Exception as exc:
        facade.drop_live_state(obj_name)
        if display_follows:
            session_display.end_stroke(committed=False)
        log_failure("end_live_stroke()", exc)
        if op is not None:
            op.report({'ERROR'}, STROKE_NOT_SAVED)
        return False
    if display_follows:
        session_display.end_stroke()
    CoreFacade.tag_redraw_areas()
    return True


def store_prepared(facade, store, *args, **kwargs) -> None:
    try:
        store(facade, *args, **kwargs)
    except Exception as exc:
        facade.drop_live_state(facade.get_obj().name)
        log_failure("brush_prep.store()", exc)
