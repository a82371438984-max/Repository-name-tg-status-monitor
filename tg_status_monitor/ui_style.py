from __future__ import annotations

import html

import streamlit as st


STATUS_COLORS = {
    "当前在线": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "在线": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "最近在线": ("#20d8ff", "rgba(32, 216, 255, 0.14)"),
    "今天": ("#4d8dff", "rgba(77, 141, 255, 0.16)"),
    "昨天": ("#38bdf8", "rgba(56, 189, 248, 0.15)"),
    "最近具体时间在线": ("#4d8dff", "rgba(77, 141, 255, 0.16)"),
    "历史具体时间在线": ("#a78bfa", "rgba(167, 139, 250, 0.17)"),
    "很久没上线": ("#c084fc", "rgba(192, 132, 252, 0.17)"),
    "隐私隐藏": ("#94a3b8", "rgba(148, 163, 184, 0.15)"),
    "无效用户名": ("#ff647c", "rgba(255, 100, 124, 0.17)"),
    "机器人账号": ("#fb923c", "rgba(251, 146, 60, 0.17)"),
    "频道用户名": ("#facc15", "rgba(250, 204, 21, 0.17)"),
    "未知": ("#94a3b8", "rgba(148, 163, 184, 0.15)"),
    "已登录": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "未登录": ("#facc15", "rgba(250, 204, 21, 0.17)"),
    "登录失败": ("#ff647c", "rgba(255, 100, 124, 0.17)"),
    "冷却中": ("#fb923c", "rgba(251, 146, 60, 0.17)"),
    "异常暂停": ("#ff647c", "rgba(255, 100, 124, 0.17)"),
    "停用": ("#94a3b8", "rgba(148, 163, 184, 0.15)"),
    "启用": ("#20d8ff", "rgba(32, 216, 255, 0.12)"),
    "可用账号": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "全局可用账号": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "全局冷却账号": ("#fb923c", "rgba(251, 146, 60, 0.17)"),
    "系统可用": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "运行中": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "正在终止": ("#fb923c", "rgba(251, 146, 60, 0.17)"),
    "已暂停": ("#facc15", "rgba(250, 204, 21, 0.17)"),
    "已终止": ("#94a3b8", "rgba(148, 163, 184, 0.15)"),
    "已停止": ("#94a3b8", "rgba(148, 163, 184, 0.15)"),
    "异常中断": ("#ff647c", "rgba(255, 100, 124, 0.18)"),
    "失败": ("#ff647c", "rgba(255, 100, 124, 0.18)"),
    "已完成": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "未运行": ("#94a3b8", "rgba(148, 163, 184, 0.15)"),
    "自检异常": ("#ff647c", "rgba(255, 100, 124, 0.18)"),
    "正常": ("#25f2a2", "rgba(37, 242, 162, 0.16)"),
    "偏大": ("#facc15", "rgba(250, 204, 21, 0.18)"),
    "高风险": ("#fb923c", "rgba(251, 146, 60, 0.18)"),
    "建议分批": ("#ff647c", "rgba(255, 100, 124, 0.18)"),
}


def inject_dashboard_css() -> None:
    st.markdown(
        """
        <style>
        :root {
            --bg: #07111f;
            --panel: rgba(10, 22, 40, 0.78);
            --panel-strong: rgba(13, 28, 52, 0.92);
            --line: rgba(125, 211, 252, 0.18);
            --line-strong: rgba(34, 211, 238, 0.34);
            --text: #e5f0ff;
            --muted: #93a4b8;
            --cyan: #22d3ee;
            --blue: #4d8dff;
            --purple: #a78bfa;
            --green: #25f2a2;
            --red: #ff647c;
        }
        [data-testid="stSidebar"],
        [data-testid="stSidebarCollapsedControl"],
        [data-testid="stSidebarCollapseButton"],
        [data-testid="collapsedControl"] {
            display: none !important;
            visibility: hidden !important;
            pointer-events: none !important;
        }
        #MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"],
        [data-testid="stStatusWidget"], .stDeployButton {
            display: none !important;
            visibility: hidden !important;
            height: 0 !important;
        }
        [data-testid="stHeader"], header {
            background: transparent !important;
            pointer-events: none;
            height: 0 !important;
        }
        [data-testid="stHeader"] button,
        header button {
            position: fixed !important;
            left: -9999px !important;
        }
        .stApp {
            color: var(--text);
            background:
                linear-gradient(rgba(125, 211, 252, 0.026) 1px, transparent 1px),
                linear-gradient(90deg, rgba(125, 211, 252, 0.022) 1px, transparent 1px),
                linear-gradient(135deg, #01030a 0%, #030712 56%, #04101c 100%);
            background-size: 44px 44px, 44px 44px, auto;
        }
        .block-container {
            padding-top: 0.75rem;
            padding-bottom: 3rem;
            padding-left: 2rem;
            padding-right: 2rem;
            max-width: none;
        }
        [data-testid="stMain"] {
            margin-left: 300px;
            width: calc(100% - 300px);
        }
        .st-key-page_body {
            min-height: calc(100vh - 190px);
        }
        .st-key-page_body > [data-testid="stVerticalBlock"] {
            min-height: calc(100vh - 190px);
        }
        .page-scroll-anchor {
            height: 1px;
            scroll-margin-top: 172px;
        }
        h1, h2, h3, h4, h5 {color: var(--text) !important; letter-spacing: 0 !important;}
        p, label, span, div {font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;}
        [data-testid="stCaptionContainer"],
        [data-testid="stCaptionContainer"] *,
        [data-testid="stHelp"],
        [data-testid="stHelp"] *,
        small {
            color: #a9bbd2 !important;
            font-size: 14px !important;
            line-height: 1.55 !important;
        }
        [data-testid="stMarkdownContainer"] p {
            line-height: 1.56;
        }
        [data-testid="stVerticalBlockBorderWrapper"] {
            background: linear-gradient(180deg, rgba(9, 20, 38, 0.93), rgba(4, 10, 22, 0.86));
            border: 1px solid var(--line) !important;
            border-radius: 8px !important;
            box-shadow: 0 18px 50px rgba(0, 0, 0, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.04);
        }
        [data-testid="stVerticalBlockBorderWrapper"]:hover {
            border-color: var(--line-strong) !important;
        }
        .fixed-nav,
        .st-key-fixed_nav {
            position: fixed;
            left: 0;
            top: 0;
            bottom: 0;
            z-index: 99999;
            width: 300px;
            padding: 20px 18px;
            box-sizing: border-box;
            display: flex;
            flex-direction: column;
            border-right: 1px solid rgba(125, 211, 252, 0.16);
            background: linear-gradient(180deg, rgba(9, 14, 27, 0.99), rgba(1, 3, 10, 0.99));
            box-shadow: 12px 0 38px rgba(0, 0, 0, 0.28);
        }
        .st-key-fixed_nav [data-testid="stVerticalBlock"] {
            height: 100%;
            gap: 0.55rem;
            overflow-y: auto;
            padding-bottom: 188px;
        }
        .app-sidebar-brand {
            padding: 18px 17px;
            border-radius: 8px;
            border: 1px solid rgba(56, 189, 248, 0.24);
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.08), rgba(37, 242, 162, 0.04)),
                rgba(4, 13, 26, 0.76);
            margin-bottom: 18px;
            box-shadow: inset 4px 0 0 rgba(56, 189, 248, 0.78), 0 12px 28px rgba(0, 0, 0, 0.18);
        }
        .app-sidebar-brand-title {
            color: #f8fbff;
            font-size: 17px;
            font-weight: 800;
            line-height: 1.3;
        }
        .app-sidebar-brand-subtitle {
            color: var(--muted);
            font-size: 12.5px;
            margin-top: 6px;
        }
        .app-sidebar-link,
        .st-key-fixed_nav .stButton > button {
            display: block;
            padding: 20px 18px;
            margin: 11px 0;
            border-radius: 8px;
            color: #dbeafe !important;
            font-size: 16px;
            font-weight: 800;
            text-decoration: none !important;
            border: 1px solid transparent;
            text-align: left;
            justify-content: flex-start;
            min-height: 70px;
            box-shadow: none;
            transform: none;
        }
        .app-sidebar-link:hover,
        .app-sidebar-link:focus,
        .st-key-fixed_nav .stButton > button:hover,
        .st-key-fixed_nav .stButton > button:focus {
            border-color: rgba(56, 189, 248, 0.62);
            background: rgba(15, 23, 42, 0.70);
            box-shadow: inset 3px 0 0 #38bdf8, 0 0 18px rgba(56, 189, 248, 0.10);
            outline: none;
        }
        .app-sidebar-link-active,
        .st-key-fixed_nav .stButton > button[kind="primary"] {
            border-color: rgba(56, 189, 248, 0.78);
            background: linear-gradient(135deg, rgba(14, 116, 144, 0.34), rgba(15, 23, 42, 0.86)) !important;
            box-shadow: inset 4px 0 0 #38bdf8, 0 0 26px rgba(56, 189, 248, 0.20);
        }
        .sidebar-status-card {
            margin-top: auto;
            position: fixed;
            left: 18px;
            right: 18px;
            bottom: 18px;
            width: 264px;
            padding: 17px 15px;
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.18);
            background: rgba(4, 13, 26, 0.72);
            z-index: 1002;
        }
        .sidebar-status-row {
            display: grid;
            grid-template-columns: 82px 1fr;
            gap: 8px;
            margin: 9px 0;
            font-size: 13px;
        }
        .sidebar-status-label {
            color: var(--muted);
        }
        .sidebar-status-value {
            color: #f8fbff;
            font-weight: 760;
            overflow-wrap: anywhere;
        }
        .top-status-bar,
        .st-key-top_status_bar {
            position: fixed;
            top: 12px;
            left: calc(300px + 2rem);
            right: 2rem;
            z-index: 900;
            overflow: hidden;
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 18px;
            align-items: center;
            padding: 18px 20px;
            border: 1px solid rgba(34, 211, 238, 0.28);
            border-radius: 8px;
            background:
                linear-gradient(100deg, rgba(34, 211, 238, 0.10), rgba(77, 141, 255, 0.04) 52%, rgba(37, 242, 162, 0.08)),
                rgba(5, 12, 25, 0.72);
            box-shadow: 0 22px 70px rgba(3, 7, 18, 0.44);
            margin-bottom: 28px;
            backdrop-filter: blur(18px);
        }
        .top-status-spacer {
            height: 156px;
        }
        .stButton > button:disabled,
        .stButton > button[disabled] {
            cursor: not-allowed !important;
            opacity: 0.56 !important;
            transform: none !important;
            box-shadow: none !important;
        }
        .stButton > button:disabled:hover,
        .stButton > button[disabled]:hover {
            cursor: not-allowed !important;
            transform: none !important;
            box-shadow: none !important;
        }
        .top-status-bar::after,
        .st-key-top_status_bar::after {
            content: "";
            position: absolute;
            left: 0;
            right: 0;
            bottom: 0;
            height: 3px;
            background: linear-gradient(90deg, var(--cyan), var(--blue), var(--green));
            opacity: 0.86;
            pointer-events: none !important;
        }
        .top-status-eyebrow {
            color: #38d9ff;
            font-size: 12px;
            font-weight: 800;
            margin-bottom: 4px;
        }
        .top-status-title {
            color: #f8fbff;
            font-size: 28px;
            font-weight: 850;
            line-height: 1.15;
        }
        .top-status-subtitle {
            margin-top: 8px;
            color: var(--muted);
            font-size: 15px;
        }
        .top-status-meta {
            display: flex;
            align-items: center;
            gap: 12px;
            flex-wrap: wrap;
            justify-content: flex-end;
            color: var(--muted);
            font-size: 13px;
        }
        .top-status-system {
            display: inline-flex;
            align-items: center;
            gap: 7px;
        }
        .top-status-task {
            display: inline-flex;
            align-items: center;
            gap: 7px;
        }
        .readonly-segment-group {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 10px;
            margin: 4px 0 10px;
        }
        .readonly-segment {
            min-height: 42px;
            display: flex;
            align-items: center;
            justify-content: center;
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.16);
            background: rgba(4, 13, 26, 0.64);
            color: #9fb1c7;
            font-size: 14px;
            font-weight: 760;
        }
        .readonly-segment--active {
            color: #eafff7;
            border-color: rgba(37, 242, 162, 0.72);
            background:
                linear-gradient(135deg, rgba(37, 242, 162, 0.18), rgba(34, 211, 238, 0.12)),
                rgba(4, 13, 26, 0.78);
            box-shadow: 0 0 18px rgba(37, 242, 162, 0.18), inset 0 0 0 1px rgba(37, 242, 162, 0.12);
        }
        .overview-hero {
            display: grid;
            grid-template-columns: minmax(0, 1fr) minmax(220px, 280px);
            gap: 18px;
            align-items: center;
            margin-bottom: 16px;
            padding: 20px 20px;
            border-radius: 8px;
            border: 1px solid rgba(56, 189, 248, 0.28);
            background:
                linear-gradient(120deg, rgba(30, 64, 85, 0.54), rgba(12, 30, 31, 0.52)),
                rgba(3, 10, 19, 0.72);
        }
        .overview-kicker {
            color: #38d9ff;
            font-size: 12px;
            font-weight: 850;
            margin-bottom: 8px;
        }
        .overview-title {
            color: #f8fbff;
            font-size: 30px;
            font-weight: 850;
            line-height: 1.2;
        }
        .overview-title--hidden {
            display: none;
        }
        .overview-copy {
            color: var(--muted);
            font-size: 15px;
            margin-top: 9px;
            line-height: 1.5;
            overflow-wrap: anywhere;
        }
        .overview-side-card {
            padding: 18px;
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.18);
            background: rgba(3, 7, 18, 0.52);
        }
        .overview-side-title {
            color: #f8fbff;
            font-size: 17px;
            font-weight: 800;
            margin-top: 10px;
        }
        .overview-side-detail {
            color: var(--muted);
            font-size: 13px;
            margin-top: 8px;
            overflow-wrap: anywhere;
        }
        .section-title {
            display: flex;
            align-items: center;
            gap: 10px;
            margin: 0 0 14px 0;
            font-size: 20px;
            font-weight: 700;
        }
        .section-title::before {
            content: "";
            width: 4px;
            height: 22px;
            border-radius: 99px;
            background: linear-gradient(180deg, var(--cyan), var(--purple));
            box-shadow: 0 0 18px rgba(34, 211, 238, 0.55);
            pointer-events: none !important;
        }
        .metric-card {
            min-height: 108px;
            padding: 16px 16px 14px;
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.16);
            background: linear-gradient(180deg, rgba(31, 41, 55, 0.66), rgba(15, 23, 42, 0.64));
            box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
        }
        .metric-card--featured {
            border-color: rgba(34, 211, 238, 0.44);
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.16), rgba(37, 242, 162, 0.10)),
                rgba(7, 19, 36, 0.78);
            box-shadow: 0 0 26px rgba(34, 211, 238, 0.12), inset 0 1px 0 rgba(255,255,255,0.06);
        }
        .metric-card--green {
            border-color: rgba(37, 242, 162, 0.42);
        }
        .metric-card--yellow {
            border-color: rgba(250, 204, 21, 0.46);
        }
        .metric-card--orange {
            border-color: rgba(251, 146, 60, 0.50);
        }
        .metric-card--red {
            border-color: rgba(255, 100, 124, 0.54);
        }
        .metric-card--blue {
            border-color: rgba(56, 189, 248, 0.46);
        }
        .metric-card:hover {
            border-color: rgba(34, 211, 238, 0.36);
            background: rgba(7, 19, 36, 0.72);
        }
        .metric-label {
            color: var(--muted);
            font-size: 13.5px;
            margin-bottom: 8px;
            white-space: nowrap;
        }
        .metric-value {
            color: #f8fbff;
            font-size: 26px;
            font-weight: 760;
            line-height: 1.2;
            overflow-wrap: anywhere;
        }
        .metric-hint {
            color: #9aabc1;
            font-size: 13.5px;
            margin-top: 5px;
            line-height: 1.45;
        }
        .self-check-panel {
            display: grid;
            grid-template-columns: 190px minmax(0, 1fr);
            gap: 18px;
            align-items: center;
            padding: 18px;
            border-radius: 8px;
            border: 1px solid rgba(37, 242, 162, 0.24);
            background:
                linear-gradient(135deg, rgba(37, 242, 162, 0.12), rgba(34, 211, 238, 0.08)),
                rgba(4, 13, 26, 0.62);
        }
        .self-check-ring {
            --percent: 0;
            width: 154px;
            aspect-ratio: 1;
            border-radius: 50%;
            display: grid;
            place-items: center;
            margin: 0 auto;
            background:
                radial-gradient(circle at center, #07111f 0 58%, transparent 59%),
                conic-gradient(var(--green) calc(var(--percent) * 1%), rgba(148, 163, 184, 0.18) 0);
            border: 1px solid rgba(125, 211, 252, 0.20);
            box-shadow: 0 0 34px rgba(37, 242, 162, 0.14);
        }
        .self-check-ring-value {
            color: #f8fbff;
            font-size: 31px;
            font-weight: 860;
            line-height: 1;
        }
        .self-check-ring-label {
            color: var(--muted);
            font-size: 13.5px;
            margin-top: 6px;
            text-align: center;
        }
        .self-check-summary-title {
            color: #f8fbff;
            font-size: 18px;
            font-weight: 820;
            margin-bottom: 6px;
        }
        .self-check-summary-copy {
            color: var(--muted);
            font-size: 14px;
            margin-bottom: 12px;
        }
        .self-check-list {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 8px;
        }
        .self-check-item {
            min-width: 0;
            display: flex;
            gap: 8px;
            align-items: center;
            padding: 9px 10px;
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.13);
            background: rgba(3, 7, 18, 0.34);
            color: #dbeafe;
            font-size: 13.5px;
            overflow-wrap: anywhere;
        }
        .self-check-dot {
            flex: 0 0 auto;
            width: 9px;
            height: 9px;
            border-radius: 50%;
            background: var(--green);
            box-shadow: 0 0 14px rgba(37, 242, 162, 0.45);
        }
        .self-check-item--warn .self-check-dot {
            background: #fb923c;
            box-shadow: 0 0 14px rgba(251, 146, 60, 0.48);
        }
        .self-check-item--error .self-check-dot {
            background: var(--red);
            box-shadow: 0 0 14px rgba(255, 100, 124, 0.48);
        }
        .status-badge {
            display: inline-flex;
            align-items: center;
            border-radius: 999px;
            padding: 5px 10px;
            font-size: 12px;
            font-weight: 700;
            border: 1px solid currentColor;
            box-shadow: 0 0 22px color-mix(in srgb, currentColor 22%, transparent);
            white-space: nowrap;
        }
        .task-banner {
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 16px;
            align-items: center;
            padding: 15px 16px;
            margin: 4px 0 14px;
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.18);
            background: linear-gradient(135deg, rgba(4, 13, 26, 0.82), rgba(13, 28, 52, 0.72));
        }
        .task-banner-title {
            color: #f8fbff;
            font-size: 16px;
            font-weight: 780;
            line-height: 1.35;
            overflow-wrap: anywhere;
        }
        .task-banner-detail {
            color: #a9bbd2;
            font-size: 14px;
            margin-top: 4px;
            line-height: 1.45;
            overflow-wrap: anywhere;
        }
        .task-banner-accent {
            width: 92px;
            height: 8px;
            border-radius: 999px;
            background: linear-gradient(90deg, var(--blue), var(--cyan), var(--green));
            box-shadow: 0 0 20px rgba(34, 211, 238, 0.24);
        }
        .ui-subsection {
            margin: 18px 0 10px;
            display: flex;
            flex-direction: column;
            align-items: flex-start;
            justify-content: flex-start;
            gap: 4px;
            border-bottom: 1px solid rgba(125, 211, 252, 0.12);
            padding-bottom: 8px;
        }
        .ui-subsection-title {
            color: #f8fbff;
            font-size: 15px;
            font-weight: 820;
        }
        .ui-subsection-detail {
            color: #a9bbd2;
            font-size: 14px;
            text-align: left;
            line-height: 1.45;
            max-width: 760px;
        }
        .ui-info-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 10px;
            margin: 10px 0 14px;
        }
        .ui-info-pill {
            border: 1px solid rgba(125, 211, 252, 0.14);
            border-radius: 8px;
            background: rgba(4, 13, 26, 0.52);
            padding: 12px 14px;
        }
        .ui-info-label {
            color: #a9bbd2;
            font-size: 13.5px;
            margin-bottom: 5px;
        }
        .ui-info-value {
            color: #f8fbff;
            font-size: 15px;
            font-weight: 780;
            overflow-wrap: anywhere;
        }
        .stButton > button, .stLinkButton > a {
            border-radius: 8px !important;
            border: 1px solid rgba(125, 211, 252, 0.24) !important;
            background: rgba(15, 23, 42, 0.84) !important;
            color: #e5f0ff !important;
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.05);
            transition: border-color .16s ease, transform .16s ease, box-shadow .16s ease;
        }
        .stButton > button:hover, .stLinkButton > a:hover {
            border-color: rgba(34, 211, 238, 0.72) !important;
            box-shadow: 0 0 22px rgba(34, 211, 238, 0.16);
            transform: translateY(-1px);
        }
        .stButton > button[kind="primary"] {
            background: linear-gradient(135deg, rgba(21, 117, 255, 0.42), rgba(34, 211, 238, 0.30)) !important;
            color: #f8fbff !important;
            border-color: rgba(56, 189, 248, 0.82) !important;
            font-weight: 800 !important;
        }
        [data-testid="stMetric"] {
            background: rgba(4, 13, 26, 0.58);
            border: 1px solid rgba(125, 211, 252, 0.16);
            border-radius: 8px;
            padding: 14px 14px 12px;
        }
        [data-testid="stDataFrame"], [data-testid="stTable"] {
            border-radius: 8px;
            overflow: hidden;
            border: 1px solid rgba(125, 211, 252, 0.14);
            font-size: 14px;
        }
        [data-testid="stDataFrame"] canvas {
            font-size: 14px !important;
        }
        div[data-testid="stTextArea"] textarea {
            background: #050b16 !important;
            color: #c8f7ff !important;
            border: 1px solid rgba(34, 211, 238, 0.18) !important;
            border-radius: 8px !important;
            font-family: "SFMono-Regular", Consolas, monospace !important;
            font-size: 12px !important;
        }
        .log-scroll {
            height: 360px;
            overflow: auto;
            padding: 14px 16px;
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.16);
            background: #050b16;
            color: #c8f7ff;
            font-family: "SFMono-Regular", Consolas, monospace;
            font-size: 13.5px;
            line-height: 1.62;
            white-space: pre-wrap;
        }
        .log-line--error {
            color: #ff8da0;
            background: rgba(255, 100, 124, 0.08);
        }
        .log-line--warning {
            color: #ffd166;
            background: rgba(251, 146, 60, 0.08);
        }
        .log-line--info {
            color: #c8f7ff;
        }
        div[data-testid="stAlert"] {
            border-radius: 8px;
            border: 1px solid rgba(125, 211, 252, 0.18);
            background: rgba(4, 13, 26, 0.64);
        }
        div[data-testid="stAlert"] [data-testid="stMarkdownContainer"],
        div[data-testid="stAlert"] [data-testid="stMarkdownContainer"] * {
            font-size: 14px !important;
            line-height: 1.56 !important;
        }
        [class*="st-key-foldout_"] [data-testid="stCheckbox"] {
            min-height: 48px;
            margin: 8px 0 10px;
            padding: 10px 12px;
            border: 1px solid rgba(125, 211, 252, 0.30);
            border-radius: 8px;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.08), rgba(37, 242, 162, 0.04)),
                rgba(4, 13, 26, 0.70);
        }
        [class*="st-key-foldout_"] [data-testid="stCheckbox"] label,
        [class*="st-key-foldout_"] [data-testid="stCheckbox"] label * {
            color: #dbeafe !important;
            font-size: 14px !important;
            font-weight: 780 !important;
            line-height: 1.4 !important;
        }
        [class*="st-key-foldout_"] .stButton > button {
            width: 100%;
            min-height: 52px;
            margin: 8px 0 10px !important;
            padding: 12px 14px !important;
            justify-content: flex-start !important;
            text-align: left !important;
            border: 1px solid rgba(125, 211, 252, 0.30) !important;
            border-radius: 8px !important;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.08), rgba(37, 242, 162, 0.04)),
                rgba(4, 13, 26, 0.70) !important;
            color: #dbeafe !important;
            font-size: 14px !important;
            font-weight: 780 !important;
            line-height: 1.4 !important;
        }
        [class*="st-key-foldout_"] .stButton > button:hover,
        [class*="st-key-foldout_"] .stButton > button:focus {
            border-color: rgba(34, 211, 238, 0.58) !important;
            box-shadow: 0 0 20px rgba(34, 211, 238, 0.10), inset 0 1px 0 rgba(255,255,255,0.04) !important;
            transform: none !important;
        }
        input, textarea, [data-baseweb="select"] > div {
            background-color: rgba(4, 13, 26, 0.82) !important;
            color: #e5f0ff !important;
            border-color: rgba(125, 211, 252, 0.22) !important;
        }
        [data-testid="stFileUploaderDropzone"] {
            background: rgba(4, 13, 26, 0.54) !important;
            border-color: rgba(34, 211, 238, 0.28) !important;
            border-radius: 8px !important;
        }
        .stProgress > div > div > div > div {
            background: linear-gradient(90deg, #1575ff, #22d3ee, #25f2a2) !important;
        }
        :root {
            --bg: #01040b;
            --panel: rgba(6, 15, 29, 0.82);
            --panel-strong: rgba(8, 20, 36, 0.94);
            --line: rgba(94, 234, 212, 0.18);
            --line-strong: rgba(34, 211, 238, 0.50);
            --text: #eef7ff;
            --muted: #a9bbd2;
        }
        @keyframes consoleFadeIn {
            from {
                opacity: 0;
                transform: translateY(8px);
            }
            to {
                opacity: 1;
                transform: translateY(0);
            }
        }
        @keyframes badgeGlow {
            0%, 100% {
                box-shadow: 0 0 16px color-mix(in srgb, currentColor 18%, transparent);
            }
            50% {
                box-shadow: 0 0 26px color-mix(in srgb, currentColor 32%, transparent);
            }
        }
        @keyframes progressFlow {
            0% { background-position: 0% 50%; }
            100% { background-position: 160% 50%; }
        }
        .stApp {
            background:
                radial-gradient(circle at 12% 2%, rgba(37, 242, 162, 0.10), transparent 30%),
                radial-gradient(circle at 86% 0%, rgba(34, 211, 238, 0.11), transparent 32%),
                linear-gradient(rgba(125, 211, 252, 0.026) 1px, transparent 1px),
                linear-gradient(90deg, rgba(125, 211, 252, 0.020) 1px, transparent 1px),
                linear-gradient(135deg, #010208 0%, #020815 46%, #01040b 100%);
            background-size: auto, auto, 52px 52px, 52px 52px, auto;
        }
        [data-testid="stMain"] {
            margin-left: 318px;
            width: calc(100% - 318px);
        }
        .block-container {
            padding-left: 1.7rem;
            padding-right: 1.7rem;
        }
        .fixed-nav,
        .st-key-fixed_nav {
            width: 318px;
            padding: 22px 18px;
            background:
                linear-gradient(180deg, rgba(10, 17, 31, 0.99), rgba(1, 4, 11, 0.99)),
                radial-gradient(circle at 10% 0%, rgba(34, 211, 238, 0.11), transparent 42%);
            border-right-color: rgba(94, 234, 212, 0.18);
            box-shadow: 16px 0 42px rgba(0, 0, 0, 0.34);
        }
        .app-sidebar-brand {
            padding: 20px 18px;
            margin-bottom: 22px;
            min-height: 78px;
            display: flex;
            flex-direction: column;
            justify-content: center;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.12), rgba(37, 242, 162, 0.06)),
                rgba(9, 18, 33, 0.88);
            border-color: rgba(125, 211, 252, 0.28);
            box-shadow: inset 4px 0 0 rgba(56, 189, 248, 0.86), 0 14px 34px rgba(0, 0, 0, 0.22);
        }
        .app-sidebar-brand-title {
            font-size: 18px;
            font-weight: 850;
        }
        .app-sidebar-brand-subtitle {
            font-size: 13.5px;
            color: #a9bbd2;
        }
        .app-sidebar-link,
        .st-key-fixed_nav .stButton > button {
            min-height: 78px;
            padding: 22px 18px !important;
            margin: 13px 0 !important;
            font-size: 17px !important;
            background: rgba(12, 18, 32, 0.62) !important;
            border-color: rgba(125, 211, 252, 0.14) !important;
        }
        .app-sidebar-link:hover,
        .app-sidebar-link:focus,
        .st-key-fixed_nav .stButton > button:hover,
        .st-key-fixed_nav .stButton > button:focus {
            border-color: rgba(56, 189, 248, 0.76) !important;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.16), rgba(15, 23, 42, 0.82)) !important;
            box-shadow: inset 4px 0 0 #38d9ff, 0 0 24px rgba(56, 189, 248, 0.20);
        }
        .app-sidebar-link-active,
        .st-key-fixed_nav .stButton > button[kind="primary"] {
            color: #f8fbff !important;
            border-color: rgba(56, 189, 248, 0.88) !important;
            background:
                linear-gradient(135deg, rgba(14, 165, 233, 0.30), rgba(20, 184, 166, 0.16)),
                rgba(15, 23, 42, 0.90) !important;
            box-shadow: inset 5px 0 0 #38d9ff, 0 0 30px rgba(34, 211, 238, 0.26);
        }
        .sidebar-status-card {
            padding: 18px 16px;
            left: 18px;
            right: auto;
            bottom: 18px;
            width: 282px;
            background:
                linear-gradient(180deg, rgba(8, 20, 36, 0.88), rgba(3, 8, 17, 0.88));
            border-color: rgba(125, 211, 252, 0.22);
            box-shadow: 0 18px 36px rgba(0, 0, 0, 0.26), inset 0 1px 0 rgba(255,255,255,0.05);
        }
        .sidebar-status-row {
            grid-template-columns: 86px 1fr;
            font-size: 13.5px;
            margin: 10px 0;
        }
        .top-status-bar,
        .st-key-top_status_bar {
            left: calc(318px + 1.7rem);
            right: 1.7rem;
            top: 14px;
            padding: 19px 22px;
            background:
                linear-gradient(105deg, rgba(34, 211, 238, 0.12), rgba(77, 141, 255, 0.04) 48%, rgba(37, 242, 162, 0.10)),
                rgba(2, 7, 16, 0.82);
            border-color: rgba(56, 189, 248, 0.36);
            box-shadow: 0 24px 72px rgba(0, 0, 0, 0.48), inset 0 1px 0 rgba(255,255,255,0.05);
        }
        .top-status-spacer {
            height: 164px;
        }
        .top-status-title {
            font-size: 29px;
        }
        .top-status-subtitle,
        .overview-copy,
        .task-banner-detail,
        .ui-subsection-detail,
        .metric-hint,
        .overview-side-detail {
            color: #b3c4d8;
        }
        [data-testid="stVerticalBlockBorderWrapper"],
        .st-key-actions_params_panel,
        .st-key-actions_precheck_panel,
        .st-key-actions_operations_panel,
        .st-key-actions_runtime_panel,
        .st-key-actions_results_panel {
            animation: consoleFadeIn .28s ease both;
        }
        [data-testid="stVerticalBlockBorderWrapper"] {
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.055), rgba(37, 242, 162, 0.025)),
                linear-gradient(180deg, rgba(9, 20, 36, 0.94), rgba(3, 8, 18, 0.90));
            border-color: rgba(94, 234, 212, 0.20) !important;
            box-shadow: 0 22px 58px rgba(0, 0, 0, 0.36), inset 0 1px 0 rgba(255,255,255,0.05);
        }
        [data-testid="stVerticalBlockBorderWrapper"]:hover {
            border-color: rgba(34, 211, 238, 0.46) !important;
            box-shadow: 0 24px 64px rgba(0, 0, 0, 0.38), 0 0 24px rgba(34, 211, 238, 0.07);
        }
        .st-key-actions_params_panel,
        .st-key-actions_precheck_panel,
        .st-key-actions_operations_panel,
        .st-key-actions_runtime_panel,
        .st-key-actions_results_panel {
            padding: 16px 16px 14px;
            margin: 0 0 16px;
            border: 1px solid rgba(125, 211, 252, 0.16);
            border-radius: 8px;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.045), rgba(37, 242, 162, 0.025)),
                rgba(4, 13, 26, 0.54);
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.04);
        }
        .st-key-actions_operations_panel {
            border-color: rgba(56, 189, 248, 0.28);
        }
        .st-key-actions_runtime_panel {
            border-color: rgba(37, 242, 162, 0.22);
        }
        .overview-hero {
            min-height: 168px;
            padding: 28px 28px;
            grid-template-columns: minmax(0, 1fr) minmax(260px, 320px);
            background:
                radial-gradient(circle at 15% 12%, rgba(34, 211, 238, 0.16), transparent 42%),
                linear-gradient(120deg, rgba(19, 53, 70, 0.56), rgba(8, 26, 28, 0.62)),
                rgba(2, 7, 16, 0.82);
            border-color: rgba(56, 189, 248, 0.38);
            box-shadow: 0 24px 64px rgba(0, 0, 0, 0.34), inset 0 1px 0 rgba(255,255,255,0.05);
        }
        .overview-title {
            font-size: 34px;
        }
        .overview-side-card {
            min-height: 116px;
            background: rgba(1, 6, 14, 0.62);
            border-color: rgba(125, 211, 252, 0.26);
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.04);
        }
        .metric-card {
            position: relative;
            min-height: 124px;
            padding: 18px 17px 16px;
            overflow: hidden;
            background:
                linear-gradient(135deg, rgba(255, 255, 255, 0.035), transparent 52%),
                linear-gradient(180deg, rgba(24, 32, 46, 0.76), rgba(9, 15, 27, 0.72));
            transition: border-color .18s ease, transform .18s ease, box-shadow .18s ease, background .18s ease;
        }
        .metric-card::before {
            content: "";
            position: absolute;
            top: 15px;
            left: 16px;
            width: 34px;
            height: 2px;
            border-radius: 999px;
            background: linear-gradient(90deg, var(--cyan), var(--green));
            box-shadow: 0 0 14px rgba(34, 211, 238, 0.40);
            pointer-events: none !important;
        }
        .metric-label {
            margin-top: 13px;
            color: #aebed2;
            font-size: 14px;
        }
        .metric-value {
            font-size: 30px;
            font-weight: 850;
        }
        .metric-hint {
            font-size: 14px;
        }
        .metric-card:hover {
            transform: translateY(-2px);
            border-color: rgba(34, 211, 238, 0.48);
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.08), rgba(37, 242, 162, 0.035)),
                rgba(8, 20, 36, 0.82);
            box-shadow: 0 18px 42px rgba(0, 0, 0, 0.24), 0 0 22px rgba(34, 211, 238, 0.10);
        }
        .metric-card--featured {
            border-color: rgba(34, 211, 238, 0.55);
            box-shadow: 0 0 34px rgba(34, 211, 238, 0.12), inset 0 1px 0 rgba(255,255,255,0.06);
        }
        .self-check-panel {
            grid-template-columns: 220px minmax(0, 1fr);
            padding: 22px;
            background:
                radial-gradient(circle at 10% 20%, rgba(37, 242, 162, 0.14), transparent 42%),
                linear-gradient(135deg, rgba(37, 242, 162, 0.10), rgba(34, 211, 238, 0.07)),
                rgba(4, 13, 26, 0.66);
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.05);
        }
        .self-check-ring {
            width: 178px;
            box-shadow: 0 0 42px rgba(37, 242, 162, 0.20), inset 0 0 28px rgba(34, 211, 238, 0.05);
        }
        .self-check-ring-value {
            font-size: 36px;
        }
        .self-check-summary-title {
            font-size: 20px;
        }
        .self-check-item {
            min-height: 38px;
            font-size: 14px;
            background: rgba(1, 6, 14, 0.42);
        }
        .status-badge {
            padding: 6px 11px;
            font-size: 12.5px;
            font-weight: 820;
            animation: badgeGlow 2.8s ease-in-out infinite;
        }
        .task-banner {
            padding: 17px 18px;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.07), rgba(37, 242, 162, 0.05)),
                rgba(4, 13, 26, 0.76);
        }
        .task-banner-title {
            font-size: 17px;
        }
        .ui-subsection {
            margin: 20px 0 12px;
            border-bottom-color: rgba(125, 211, 252, 0.16);
        }
        .ui-subsection-title {
            font-size: 16px;
            font-weight: 850;
        }
        .ui-subsection-detail {
            font-size: 14px;
        }
        .readonly-segment {
            min-height: 48px;
            font-size: 14.5px;
        }
        .readonly-segment--active {
            box-shadow: 0 0 24px rgba(37, 242, 162, 0.22), inset 0 0 0 1px rgba(37, 242, 162, 0.18);
        }
        .stButton > button, .stLinkButton > a {
            min-height: 42px;
        }
        .stButton > button:hover, .stLinkButton > a:hover {
            box-shadow: 0 0 24px rgba(34, 211, 238, 0.20), inset 0 1px 0 rgba(255,255,255,0.08);
        }
        .stButton > button[kind="primary"] {
            box-shadow: 0 0 22px rgba(34, 211, 238, 0.18), inset 0 1px 0 rgba(255,255,255,0.08);
        }
        [data-testid="stFileUploaderDropzone"] {
            min-height: 116px;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.08), rgba(37, 242, 162, 0.04)),
                rgba(4, 13, 26, 0.68) !important;
            border-color: rgba(34, 211, 238, 0.38) !important;
        }
        [data-testid="stFileUploader"],
        [data-testid="stFileUploaderDropzone"],
        .st-key-username_import_upload,
        .st-key-string_session_upload {
            position: relative !important;
            z-index: 20 !important;
            pointer-events: auto !important;
        }
        [class*="st-key-foldout_"] [data-testid="stCheckbox"] {
            min-height: 52px;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.10), rgba(37, 242, 162, 0.05)),
                rgba(4, 13, 26, 0.78);
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.04);
        }
        [class*="st-key-foldout_"] [data-testid="stCheckbox"]:hover {
            border-color: rgba(34, 211, 238, 0.58);
            box-shadow: 0 0 20px rgba(34, 211, 238, 0.10), inset 0 1px 0 rgba(255,255,255,0.04);
        }
        [class*="st-key-foldout_"] .stButton > button {
            min-height: 56px;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.10), rgba(37, 242, 162, 0.05)),
                rgba(4, 13, 26, 0.78) !important;
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.04);
        }
        [data-testid="stDataFrame"], [data-testid="stTable"] {
            border-color: rgba(125, 211, 252, 0.20);
            box-shadow: 0 14px 34px rgba(0, 0, 0, 0.16);
        }
        input, textarea, [data-baseweb="select"] > div {
            min-height: 40px;
            background-color: rgba(1, 6, 14, 0.88) !important;
            border-color: rgba(125, 211, 252, 0.28) !important;
        }
        [data-testid="stCaptionContainer"],
        [data-testid="stCaptionContainer"] *,
        [data-testid="stHelp"],
        [data-testid="stHelp"] *,
        .metric-hint,
        .ui-info-label,
        .overview-side-detail,
        small {
            font-size: 14px !important;
            color: #b3c4d8 !important;
        }
        .stProgress > div > div > div > div {
            background: linear-gradient(90deg, #1575ff, #22d3ee, #25f2a2, #22d3ee) !important;
            background-size: 180% 100% !important;
            animation: progressFlow 2.4s linear infinite;
            transition: width .36s ease;
        }
        @media (prefers-reduced-motion: reduce) {
            [data-testid="stVerticalBlockBorderWrapper"],
            .st-key-actions_params_panel,
            .st-key-actions_precheck_panel,
            .st-key-actions_operations_panel,
            .st-key-actions_runtime_panel,
            .st-key-actions_results_panel,
            .status-badge,
            .stProgress > div > div > div > div {
                animation: none !important;
                transition: none !important;
            }
        }
        :root {
            --sidebar-width: 318px;
            --content-gutter: clamp(12px, 1.7vw, 28px);
            --fixed-header-top: 14px;
            --top-status-space: 164px;
        }
        [data-testid="stMain"] {
            margin-left: var(--sidebar-width) !important;
            width: calc(100vw - var(--sidebar-width)) !important;
            max-width: calc(100vw - var(--sidebar-width)) !important;
            min-width: 0 !important;
            overflow-x: clip !important;
        }
        .block-container {
            width: 100% !important;
            max-width: none !important;
            box-sizing: border-box !important;
            padding-left: var(--content-gutter) !important;
            padding-right: var(--content-gutter) !important;
        }
        .st-key-page_body,
        .st-key-page_body > [data-testid="stVerticalBlock"],
        [data-testid="stVerticalBlock"],
        [data-testid="stHorizontalBlock"],
        [data-testid="column"] {
            min-width: 0 !important;
            max-width: 100% !important;
        }
        .top-status-bar,
        .st-key-top_status_bar {
            position: fixed !important;
            top: var(--fixed-header-top) !important;
            left: calc(var(--sidebar-width) + var(--content-gutter)) !important;
            right: var(--content-gutter) !important;
            width: calc(100vw - var(--sidebar-width) - (var(--content-gutter) * 2)) !important;
            max-width: calc(100vw - var(--sidebar-width) - (var(--content-gutter) * 2)) !important;
            z-index: 90000 !important;
            box-sizing: border-box !important;
            margin: 0 !important;
            background:
                linear-gradient(105deg, rgba(34, 211, 238, 0.14), rgba(77, 141, 255, 0.05) 48%, rgba(37, 242, 162, 0.11)),
                #020710 !important;
            background-color: #020710 !important;
            backdrop-filter: blur(18px) saturate(140%);
            -webkit-backdrop-filter: blur(18px) saturate(140%);
            isolation: isolate;
        }
        .st-key-top_status_bar > [data-testid="stVerticalBlock"] {
            display: grid !important;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 16px;
            align-items: center;
        }
        .top-status-content {
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 18px;
            align-items: center;
            min-width: 0;
            width: 100%;
        }
        .top-status-copy {
            min-width: 0;
        }
        .st-key-top_status_bar .stButton {
            width: auto !important;
            justify-self: end;
        }
        .st-key-top_status_bar .stButton > button {
            min-height: 38px !important;
            padding: 8px 14px !important;
            border-color: rgba(56, 189, 248, 0.42) !important;
            background:
                linear-gradient(135deg, rgba(34, 211, 238, 0.14), rgba(37, 242, 162, 0.07)),
                #07111f !important;
            color: #e5f0ff !important;
            font-size: 13.5px !important;
            font-weight: 800 !important;
            white-space: nowrap;
        }
        .st-key-top_status_bar .stButton > button:hover {
            border-color: rgba(34, 211, 238, 0.78) !important;
            box-shadow: 0 0 22px rgba(34, 211, 238, 0.20), inset 0 1px 0 rgba(255,255,255,0.08) !important;
        }
        .top-status-spacer {
            height: var(--top-status-space) !important;
        }
        .page-scroll-anchor {
            scroll-margin-top: calc(var(--top-status-space) + 18px) !important;
        }
        .top-status-meta {
            min-width: 0;
        }
        .top-status-meta > span {
            min-width: 0;
            overflow-wrap: anywhere;
        }
        .metric-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr));
            gap: 14px;
            margin: 0 0 16px;
            width: 100%;
            min-width: 0;
        }
        .metric-grid--cols-3 {
            grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr));
        }
        .metric-grid--cols-5 {
            grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr));
        }
        .metric-card {
            min-width: 0;
        }
        .overview-hero,
        .self-check-panel,
        .task-banner,
        .readonly-segment-group,
        .ui-info-grid {
            min-width: 0;
            max-width: 100%;
        }
        .overview-hero {
            grid-template-columns: minmax(0, 1fr) minmax(min(100%, 260px), 320px);
        }
        [data-testid="stDataFrame"],
        [data-testid="stTable"] {
            max-width: 100% !important;
            overflow-x: auto !important;
        }
        [data-testid="stDataFrame"] > div,
        [data-testid="stTable"] > div {
            max-width: 100% !important;
        }
        @media (max-width: 1180px) {
            :root {
                --top-status-space: 224px;
            }
            .top-status-bar,
            .st-key-top_status_bar {
                grid-template-columns: 1fr !important;
            }
            .st-key-top_status_bar > [data-testid="stVerticalBlock"],
            .top-status-content {
                grid-template-columns: 1fr !important;
            }
            .st-key-top_status_bar .stButton {
                justify-self: start;
            }
            .top-status-meta {
                justify-content: flex-start !important;
            }
            .overview-hero {
                grid-template-columns: 1fr !important;
            }
        }
        @media (max-width: 900px) {
            :root {
                --sidebar-width: 0px;
                --content-gutter: 1rem;
                --fixed-header-top: 8px;
                --top-status-space: 246px;
            }
            .fixed-nav,
            .st-key-fixed_nav {
                position: relative;
                width: auto;
                min-height: auto;
                border-right: 0;
                border-bottom: 1px solid rgba(125, 211, 252, 0.16);
            }
            [data-testid="stMain"] {
                margin-left: 0 !important;
                width: 100vw !important;
                max-width: 100vw !important;
            }
            .sidebar-status-card {
                position: relative;
                left: auto;
                right: auto;
                bottom: auto;
                width: auto;
                margin-top: 14px;
            }
            .st-key-fixed_nav [data-testid="stVerticalBlock"] {
                overflow-y: visible;
                padding-bottom: 0;
            }
            .top-status-bar,
            .st-key-top_status_bar,
            .overview-hero {
                grid-template-columns: 1fr;
            }
            .top-status-meta {
                justify-content: flex-start;
            }
            .top-status-bar,
            .st-key-top_status_bar {
                left: var(--content-gutter) !important;
                right: var(--content-gutter) !important;
                top: var(--fixed-header-top) !important;
                width: calc(100vw - (var(--content-gutter) * 2)) !important;
                max-width: calc(100vw - (var(--content-gutter) * 2)) !important;
                padding: 20px 18px;
            }
            .top-status-spacer {
                height: var(--top-status-space) !important;
            }
            .top-status-title,
            .overview-title {
                font-size: 26px;
            }
            .task-banner {
                grid-template-columns: 1fr;
            }
            .task-banner-accent {
                width: 100%;
            }
            .ui-info-grid {
                grid-template-columns: 1fr;
            }
            .self-check-panel {
                grid-template-columns: 1fr;
            }
            .self-check-list {
                grid-template-columns: 1fr;
            }
            .ui-subsection {
                align-items: flex-start;
                flex-direction: column;
            }
            .ui-subsection-detail {
                text-align: left;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_sidebar_nav(
    *,
    job_status: str,
    current_mode: str,
    monitor_status: str,
    latest_check: str,
    data_file_name: str = "users.csv",
    current_page: str = "总览",
) -> None:
    pages = [
        ("总览", "overview"),
        ("账号和数据", "accounts"),
        ("检查与导出", "actions"),
    ]

    def set_current_page(label: str, page_key: str) -> None:
        st.session_state["current_page"] = label
        anchor = st.session_state.get(f"page_anchor::{label}")
        if anchor:
            st.session_state["pending_scroll_anchor"] = anchor
        st.query_params["page"] = page_key

    with st.container(key="fixed_nav"):
        st.markdown(
            """
          <div class="app-sidebar-brand">
            <div class="app-sidebar-brand-title">Telegram 状态监控</div>
            <div class="app-sidebar-brand-subtitle">本地控制台</div>
          </div>
            """,
            unsafe_allow_html=True,
        )
        for label, page_key in pages:
            is_active = label == current_page
            if st.button(
                label,
                key=f"nav_{page_key}",
                type="primary" if is_active else "secondary",
                width="stretch",
                on_click=set_current_page,
                args=(label, page_key),
            ):
                pass
        render_sidebar_status_card(
            job_status=job_status,
            current_mode=current_mode,
            monitor_status=monitor_status,
            latest_check=latest_check,
            data_file_name=data_file_name,
        )


def render_sidebar_status_card(
    *,
    job_status: str,
    current_mode: str,
    monitor_status: str,
    latest_check: str,
    data_file_name: str = "users.csv",
) -> None:
    st.markdown(
        f"""
      <div class="sidebar-status-card">
        <div class="sidebar-status-row">
          <div class="sidebar-status-label">当前模式</div>
          <div class="sidebar-status-value">{html.escape(current_mode)}</div>
        </div>
        <div class="sidebar-status-row">
          <div class="sidebar-status-label">任务状态</div>
          <div class="sidebar-status-value">{render_status_badge(job_status)}</div>
        </div>
        <div class="sidebar-status-row">
          <div class="sidebar-status-label">监控状态</div>
          <div class="sidebar-status-value">{render_status_badge(monitor_status)}</div>
        </div>
        <div class="sidebar-status-row">
          <div class="sidebar-status-label">最近检查</div>
          <div class="sidebar-status-value">{html.escape(latest_check or "-")}</div>
        </div>
        <div class="sidebar-status-row">
          <div class="sidebar-status-label">数据文件</div>
          <div class="sidebar-status-value">{html.escape(data_file_name or "users.csv")}</div>
        </div>
      </div>
        """,
        unsafe_allow_html=True,
    )


def render_page_header(
    *,
    title: str = "总览",
    subtitle: str = "Telegram 用户状态控制面板",
    system_status: str = "系统可用",
    job_status: str = "未运行",
    latest_check: str = "",
) -> None:
    with st.container(key="top_status_bar"):
        st.markdown(
            f"""
          <div class="top-status-content">
            <div class="top-status-copy">
            <div class="top-status-eyebrow">Telegram 状态监控控制台</div>
            <div class="top-status-title">{html.escape(title)}</div>
            <div class="top-status-subtitle">{html.escape(subtitle)}</div>
            </div>
            <div class="top-status-meta">
              <span class="top-status-system">系统状态：{render_status_badge(system_status)}</span>
              <span>检查时间：{html.escape(latest_check or "-")}</span>
            </div>
          </div>
            """,
            unsafe_allow_html=True,
        )
        if st.button("刷新控制台", key="refresh_console", help="重新读取当前 dashboard 状态"):
            st.rerun()
    st.markdown(
        """
        <div class="top-status-spacer" aria-hidden="true"></div>
        """,
        unsafe_allow_html=True,
    )


def render_section_title(title: str) -> None:
    display_title = _display_section_title(title)
    anchor = _section_anchor(display_title)
    st.markdown(
        f'<div id="{html.escape(anchor)}" class="section-title">{html.escape(display_title)}</div>',
        unsafe_allow_html=True,
    )


def _display_section_title(title: str) -> str:
    value = title.strip()
    for prefix in ("一、", "二、", "三、", "四、", "五、", "六、", "七、", "八、", "九、", "十、"):
        if value.startswith(prefix):
            return value[len(prefix) :].strip()
    return value


def _section_anchor(title: str) -> str:
    for source, anchor in {
        "运行概览": "运行概览",
        "自检": "自检",
        "API 账号库": "api账号库",
        "导入用户名": "导入用户名",
        "检查与导出": "检查与导出",
        "最新结果": "最新结果",
        "日志": "日志",
    }.items():
        if source in title:
            return anchor
    return title.replace("、", "").replace("，", "").replace(",", "").replace(" ", "")


def render_status_badge(label: str) -> str:
    color, background = _color_for(label)
    escaped = html.escape(label or "-")
    return (
        f'<span class="status-badge" '
        f'style="color:{color};background:{background};">{escaped}</span>'
    )


def render_metric_card(
    label: str,
    value: object,
    hint: str = "",
    *,
    tone: str = "",
    featured: bool = False,
) -> None:
    classes = ["metric-card"]
    if tone:
        classes.append(f"metric-card--{tone}")
    if featured:
        classes.append("metric-card--featured")
    st.markdown(
        f"""
        <div class="{html.escape(' '.join(classes))}">
          <div class="metric-label">{html.escape(label)}</div>
          <div class="metric-value">{html.escape(str(value))}</div>
          <div class="metric-hint">{html.escape(hint)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_subsection_header(title: str, detail: str = "") -> None:
    st.markdown(
        f"""
        <div class="ui-subsection">
          <div class="ui-subsection-title">{html.escape(title)}</div>
          <div class="ui-subsection-detail">{html.escape(detail)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_info_pills(items: list[tuple[str, object]]) -> None:
    pills = "".join(
        (
            '<div class="ui-info-pill">'
            f'<div class="ui-info-label">{html.escape(str(label))}</div>'
            f'<div class="ui-info-value">{html.escape(str(value))}</div>'
            "</div>"
        )
        for label, value in items
    )
    st.markdown(f'<div class="ui-info-grid">{pills}</div>', unsafe_allow_html=True)


def render_self_check_panel(
    *,
    percent: int,
    passed_text: str,
    items: list[tuple[str, str]],
    has_problem: bool,
) -> None:
    safe_percent = max(0, min(100, int(percent)))
    item_html = "".join(
        (
            f'<div class="self-check-item self-check-item--{html.escape(tone)}">'
            '<span class="self-check-dot"></span>'
            f"<span>{html.escape(name)}</span>"
            "</div>"
        )
        for name, tone in items
    )
    status_text = "存在需要处理的自检项" if has_problem else "全部自检项正常"
    st.markdown(
        f"""
        <div class="self-check-panel">
          <div>
            <div class="self-check-ring" style="--percent:{safe_percent};">
              <div>
                <div class="self-check-ring-value">{safe_percent}%</div>
                <div class="self-check-ring-label">通过率</div>
              </div>
            </div>
          </div>
          <div>
            <div class="self-check-summary-title">自检通过 {html.escape(passed_text)}</div>
            <div class="self-check-summary-copy">{html.escape(status_text)}</div>
            <div class="self-check-list">{item_html}</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_overview_hero(
    *,
    title: str,
    detail: str,
    side_status: str,
    side_title: str,
    side_detail: str,
    badge_label: str,
) -> None:
    title_html = (
        f'<div class="overview-title">{html.escape(title)}</div>'
        if title.strip()
        else '<div class="overview-title overview-title--hidden" aria-hidden="true"></div>'
    )
    st.markdown(
        f"""
        <div class="overview-hero">
          <div>
            <div class="overview-kicker">状态驾驶舱</div>
            {title_html}
            <div class="overview-copy">{html.escape(detail)}</div>
          </div>
          <div class="overview-side-card">
            <div>{render_status_badge(badge_label)}</div>
            <div class="overview-side-title">{html.escape(side_status)}</div>
            <div class="overview-side-detail">{html.escape(side_title)}</div>
            <div class="overview-side-detail">{html.escape(side_detail)}</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_task_banner(title: str, detail: str, badge_label: str) -> None:
    anchor = _section_anchor(title)
    st.markdown(
        f"""
        <div id="{html.escape(anchor)}" class="task-banner">
          <div>
            <div>{render_status_badge(badge_label)}</div>
            <div class="task-banner-title">{html.escape(title)}</div>
            <div class="task-banner-detail">{html.escape(detail)}</div>
          </div>
          <div class="task-banner-accent"></div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def status_cell_style(value: object) -> str:
    color, background = _color_for(str(value))
    return (
        f"color: {color}; background-color: {background}; "
        "font-weight: 700; border-radius: 999px;"
    )


def neutral_cell_style(_: object) -> str:
    return "background-color: rgba(4, 13, 26, 0.25); color: #dbeafe;"


def _color_for(label: str) -> tuple[str, str]:
    if label.startswith("自检通过"):
        return STATUS_COLORS["已登录"]
    if label.startswith("自检异常"):
        return STATUS_COLORS["登录失败"]
    if label.startswith("最近在线于今天") or label.startswith("最近在线于昨天"):
        return STATUS_COLORS["最近具体时间在线"]
    if label.startswith("最近在线于 "):
        return STATUS_COLORS["历史具体时间在线"]
    return STATUS_COLORS.get(label, ("#cbd5e1", "rgba(148, 163, 184, 0.12)"))
