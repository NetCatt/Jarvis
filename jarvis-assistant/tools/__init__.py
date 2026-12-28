from autonomy.engine import set_autonomy_mode
from tools.architect import plan_and_dispatch
from tools.knowledge import knowledge_search, refresh_knowledge
from tools.pinterest import my_taste, pinterest_refresh, recommend
from tools.about_me import forget
from tools.apps import open_app, open_folder, search_files
from tools.daily import cancel_timer, list_timers, quick_answer, set_timer
from tools.dev_sync import sync_coding_progress
from tools.dispatch import dispatch_coding_agent
from tools.media import change_volume, get_volume, next_track, open_browser, pause_music, play_music, play_spotify, play_youtube, prev_track, search_google, set_volume
from tools.os_context import os_context
from tools.os_input import os_input
from tools.os_launch import os_launch
from tools.planner import write_agent_plan
from tools.tasks import add_task, complete_task, create_task_list, list_agenda, list_task_lists, update_task_progress
from tools.terminal import run_terminal
from tools.vision import ask_clarification, close_camera, enroll_face, open_camera, recognize_faces, see_camera, see_screen
from tools.research import arxiv_search, github_search, read_url, web_search, youtube_transcript
from tools.web_dispatch import web_dispatch

TOOL_FUNCTIONS = [
    sync_coding_progress,
    list_agenda,
    add_task,
    update_task_progress,
    complete_task,
    create_task_list,
    list_task_lists,
    write_agent_plan,
    dispatch_coding_agent,
    run_terminal,
    open_app,
    open_folder,
    search_files,
    open_browser,
    search_google,
    play_music,
    play_youtube,
    play_spotify,
    pause_music,
    next_track,
    prev_track,
    get_volume,
    set_volume,
    change_volume,
    os_input,
    os_launch,
    web_dispatch,
    os_context,
    set_timer,
    list_timers,
    cancel_timer,
    quick_answer,
    open_camera,
    close_camera,
    see_camera,
    see_screen,
    enroll_face,
    recognize_faces,
    ask_clarification,
    set_autonomy_mode,
    web_search,
    read_url,
    github_search,
    arxiv_search,
    youtube_transcript,
    plan_and_dispatch,
    knowledge_search,
    refresh_knowledge,
    recommend,
    my_taste,
    pinterest_refresh,
]
TOOL_MAP = {fn.__name__: fn for fn in TOOL_FUNCTIONS}
PRIVATE_TOOL_MAP = {fn.__name__: fn for fn in (forget,)}
