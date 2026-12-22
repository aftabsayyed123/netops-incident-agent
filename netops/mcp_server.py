"""MCP server: exposes the read-only investigation tools (and a propose-only remediation tool) to any MCP
client, e.g. Claude Desktop or an IDE agent.

Run over stdio:   python -m netops.mcp_server            (SCENARIO and SEED env vars choose the simulation)
Claude Desktop:   {"mcpServers": {"netops": {"command": "python", "args": ["-m", "netops.mcp_server"],
                                             "cwd": "/path/to/netops-incident-agent"}}}

Least privilege: there is no tool that executes a change. propose_remediation only validates and records a
proposal; execution happens in the approved workflow.
"""
import os

from mcp.server.mcpserver import MCPServer

from netops import tools
from netops.world import World, build_world

PROPOSALS: list[dict] = []


def create_server(world: World | None = None) -> MCPServer:
    world = world or build_world(os.getenv("SCENARIO", "fiber_cut_agg2"), int(os.getenv("SEED", "7")))
    server = MCPServer(name="netops", instructions="Read-only network investigation tools for a simulated telecom network.")

    def safe(fn, *args, **kwargs):
        try:
            return fn(world, *args, **kwargs)
        except tools.ToolError as error:
            return {"error": str(error)}

    @server.tool()
    def list_incidents() -> list[dict]:
        """Open incidents with severity, suspected root device and blast radius."""
        return [{"id": i.id, "severity": i.severity, "suspected_root": i.suspected_root, "blast_radius": i.blast_radius}
                for i in world.incidents.values()]

    @server.tool()
    def get_incident(incident_id: str) -> dict:
        """Full incident: devices, evidence, related config changes."""
        return safe(tools.get_incident, incident_id)

    @server.tool()
    def get_topology(device: str) -> dict:
        """Parent, children and role of a device."""
        return safe(tools.get_topology, device)

    @server.tool()
    def get_device_metrics(device: str, minutes: int = 15) -> dict:
        """Recent metrics (last, avg, max) compared with the normal average."""
        return safe(tools.get_device_metrics, device, minutes)

    @server.tool()
    def get_recent_changes(device: str | None = None, minutes: int = 60) -> list[dict] | dict:
        """Configuration changes on a device and its parent."""
        return safe(tools.get_recent_changes, device, minutes)

    @server.tool()
    def run_diagnostic(device: str, check: str) -> dict:
        """Read-only check: ping, interface_status or cpu_top."""
        return safe(tools.run_diagnostic, device, check)

    @server.tool()
    def search_runbooks(query: str) -> list[dict] | dict:
        """Search operational runbooks by symptoms."""
        return safe(tools.search_runbooks, query)

    @server.tool()
    def propose_remediation(incident_id: str, action: str, args: dict, why: str) -> dict:
        """Record a remediation PROPOSAL for human approval. Nothing is executed."""
        if incident_id not in world.incidents:
            return {"error": f"Unknown incident {incident_id}"}
        problem = tools.validate_action(world, {"action": action, "args": args})
        if problem:
            return {"accepted": False, "problem": problem}
        PROPOSALS.append({"incident_id": incident_id, "action": action, "args": args, "why": why[:300]})
        return {"accepted": True, "status": "awaiting human approval", "risk": tools.ACTIONS[action][1]}

    return server


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    create_server().run()          # stdio transport by default
