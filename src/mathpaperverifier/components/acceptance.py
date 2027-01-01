from ..core.contracts import ComponentInfo, Result
from ..core.policy import final_decision


class Acceptance:
    info = ComponentInfo("policy.accept", "3", ("policy.accept",))

    def execute(self, task, context):
        return Result(final_decision(context.inputs, proof_route=context.config["proof_route"], proof_route_nodes=context.config["proof_route_nodes"],
                                     review_request=context.config.get("review_request")))
