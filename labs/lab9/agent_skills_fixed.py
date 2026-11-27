"""
Lab 9 (FIXED) — Agent + Skill Routing (บริบท PDPA GraphRAG)
อ้างอิง outline: บทที่ 2.1 / แบบฝึกหัดที่ 5

จุดที่แก้จากต้นฉบับ (agent_skills.py ซึ่งไม่ได้นำเข้า repo นี้):
  1) แยก ROUTING_SYSTEM ออกจาก BASE_SYSTEM ให้ชัด — routing เป็นงาน classification
     ไม่ใช่งานตอบคำถาม PDPA (separation of concerns ตาม Routing pattern ของ Anthropic)
  2) temperature=0 ในรอบ routing เพื่อลด non-determinism ของการเลือก skill
  3) Validate ผลลัพธ์: chosen ต้องอยู่ใน loader.names() เท่านั้น มิฉะนั้น -> None (fallback)
  4) คง output รูปแบบ 'SKILL: <name>' ให้ตรงกับ SkillLoader.route_from_reply() เดิม
     => ไม่ต้องแก้ skill_loader.py

หมายเหตุ: ยังใช้ SkillLoader.route_from_reply() ตัวเดิม 100% (ไม่แตะ skill_loader.py)

รัน (ต้องเปิดใช้ venv และมี MCP server ที่พร้อมใช้):
      python labs/lab9/agent_skills_fixed.py "เก็บข้อมูลสุขภาพพนักงานได้ไหม"
      python labs/lab9/agent_skills_fixed.py "ฝ่าฝืนส่งข้อมูลอ่อนไหวไปต่างประเทศมีโทษเท่าไร"
      python labs/lab9/agent_skills_fixed.py "บริษัทควรทำอย่างไรจึงจะเก็บข้อมูลลูกค้าได้อย่างถูกกฎหมาย"
"""
import sys, os, json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from labs.core import llm, config
from labs.core.registry import ToolRegistry
from labs.lab9.skill_loader import SkillLoader

# ---- Prompt สำหรับ "ตอบคำถาม" (เหมือนต้นฉบับ) ----
BASE_SYSTEM = (
    "คุณคือผู้ช่วยด้านกฎหมาย PDPA ตอบเป็นภาษาไทย ใช้ MCP tools (GraphRAG) เมื่อจำเป็น "
    "อ้างอิงเฉพาะเนื้อหาที่ tool คืนมา และแยกให้ชัดว่าส่วนใดเป็น 'บทบัญญัติ' (ตัวบทมาตรา) "
    "ส่วนใดเป็น 'คำแนะนำ/ความเห็น' ห้ามเดาเลขมาตราหรือบทลงโทษเอง"
)

# ---- Prompt เฉพาะสำหรับ "routing/เลือก skill" (แยกออกจาก BASE_SYSTEM) ----
# บังคับ output ให้เป็นบรรทัด 'SKILL: <name>' ตรงกับ route_from_reply() เดิม
ROUTING_SYSTEM = (
    "คุณคือ skill router สำหรับระบบผู้ช่วยกฎหมาย PDPA\n"
    "หน้าที่เดียวของคุณคือ 'เลือก skill ที่เหมาะสมที่สุด 1 ตัว' จากรายการด้านล่าง — ไม่ใช่ตอบคำถาม\n"
    "กติกาการตอบ (สำคัญมาก):\n"
    "- ตอบเพียงบรรทัดเดียวในรูปแบบ 'SKILL: <ชื่อ skill>' เท่านั้น\n"
    "- ใช้ชื่อ skill ให้ตรงตามรายการเป๊ะ (ตัวพิมพ์และ underscore ต้องตรง)\n"
    "- ห้ามอธิบาย ห้ามใส่ข้อความอื่น ห้ามตอบเป็นประโยค\n"
    "- ถ้าไม่มี skill ใดเหมาะสมเลย ให้ตอบ 'SKILL: NONE'\n"
)


def route_skill(question: str, loader: SkillLoader) -> str | None:
    """เลือก skill ด้วย routing prompt เฉพาะ + validate ให้อยู่ในรายชื่อจริงเท่านั้น."""
    routing_system = ROUTING_SYSTEM + "\n\n" + loader.index_for_prompt()
    route_resp = llm.chat(
        messages=[
            {"role": "system", "content": routing_system},
            {"role": "user", "content": question},
        ],
        max_tokens=2000,      # โมเดลที่คิดก่อนตอบใช้ token ไปกับการคิดก่อน ค่า 30 ของต้นฉบับไม่พอ
        temperature=0,        # งาน classification — เอา determinism
    )
    raw = route_resp.choices[0].message.content or ""
    chosen = SkillLoader.route_from_reply(raw)   # ใช้ parser เดิม 100%

    # ---- validation + fallback ----
    if chosen == "NONE" or chosen not in loader.names():
        if chosen not in (None, "NONE"):
            print(f"[route] คำเตือน: LLM เลือก '{chosen}' ซึ่งไม่มีในรายชื่อ -> fallback: ไม่ใช้ skill")
        chosen = None
    return chosen


def run(question: str, loader: SkillLoader, registry: ToolRegistry, max_steps: int = 8):
    # ---- (1) Routing : ใช้ ROUTING_SYSTEM เฉพาะ (แยกจาก BASE_SYSTEM) ----
    chosen = route_skill(question, loader)
    print(f"[route] เลือก skill: {chosen or 'NONE'}")

    # ---- (2) โหลดเนื้อหาเต็มเฉพาะ skill ที่ถูกเลือก (Progressive Disclosure) ----
    skill_body = loader.load_full(chosen) if chosen else ""
    system = BASE_SYSTEM
    if skill_body:
        system += "\n\n[เนื้อหา skill ที่ใช้กับงานนี้]\n" + skill_body

    # ---- (3) ทำงานด้วย agent loop + MCP tools ----
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": question},
    ]
    for step in range(1, max_steps + 1):
        resp = llm.chat(messages=messages, tools=registry.openai_tools)
        msg = resp.choices[0].message
        if msg.tool_calls:
            print(f"[step {step}] เรียก {len(msg.tool_calls)} tool")
            messages.append({"role": "assistant", "content": msg.content or "",
                             "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
            for call in msg.tool_calls:
                args = json.loads(call.function.arguments or "{}")
                result = registry.dispatch(call.function.name, args)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
            continue
        print("-" * 60)
        print(f"[answer]\n{msg.content}")
        return msg.content
    return None


def main():
    loader = SkillLoader()
    print(f"[skills] พบ {len(loader.names())} skills: {loader.names()}")
    registry = ToolRegistry()
    n = registry.add_server(config.MCP_SERVER_URL)
    print(f"[MCP] ค้นพบ {n} tools\n")

    q = sys.argv[1] if len(sys.argv) > 1 else "เก็บข้อมูลสุขภาพพนักงานได้ไหม ถ้าฝ่าฝืนมีโทษอะไร"
    print(f"[user] {q}")
    try:
        run(q, loader, registry)
    finally:
        registry.close()


if __name__ == "__main__":
    main()
