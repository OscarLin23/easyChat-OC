SEARCH_BOX = "search_box"
SEND_BUTTON = "send_button"
SEARCH_RESULTS = "search_results"
INPUT_TOOLBAR = "input_toolbar"
CHAT_TAB = "chat_tab"
SESSION_LIST = "session_list"


ROLE_SELECTORS = {
    SEARCH_BOX: {
        "type_keywords": ["EditControl"],
        "preferred_zone": "left_top",
    },
    SEND_BUTTON: {
        "type_keywords": ["ButtonControl"],
        "preferred_zone": "right_bottom",
    },
    SEARCH_RESULTS: {
        "type_keywords": ["ListControl"],
        "preferred_zone": "left_middle",
    },
    SESSION_LIST: {
        "type_keywords": ["ListControl"],
        "preferred_zone": "left_middle",
    },
    INPUT_TOOLBAR: {
        "type_keywords": ["ToolBarControl"],
        "preferred_zone": "right_middle",
    },
    CHAT_TAB: {
        "type_keywords": ["ButtonControl"],
        "preferred_zone": "left_middle",
    },
}
