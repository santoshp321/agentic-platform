# Frontend Proposal for Phase 1.5

Status: proposed for review. No frontend implementation has started.

## Stack and local development

Use React, TypeScript, and Vite. Use npm for project scripts and dependency management. Run the frontend separately from the backend. Configure Vite to proxy `/api` requests to the local Spring Boot server so the browser uses one local origin during development and no separate CORS configuration is needed.

## Main screen and flow

Use one simple support workspace:

1. Enter a generated order number and look up the order.
2. Show product summary, order status, shipment status/delivery time, and status histories.
3. Present only valid next lifecycle choices in the UI where practical; still rely on backend validation as authoritative.
4. Show return eligibility, deadline, and backend reason/message. If eligible and there is no existing return, let the user select a return reason and optionally enter a description, then submit.
5. For an existing return, provide simulated APPROVED/REJECTED actions while it is REQUESTED. Approval response displays the initiated refund.
6. For an initiated refund, provide simulated success/failure choices and display the final status.

The UI lists the seeded products and lets the user create an order by selecting one product; the API always creates exactly one unit. Use the seeded `ORD-DEMO-0001` to make the first workflow discoverable; allow users to enter any known order number.

## API use

Call only endpoints in `docs/architecture/rest-api-proposal.md`. Product listing and order creation use product SKU and create one-unit orders. The order status API is the single entry point for `IN_PROGRESS`, `SHIPPED`, `DELIVERED`, and `CANCELLED`; the backend coordinates shipment changes. Return and refund status endpoints accept only their documented decisions/outcomes. Display the API's `code` and `message` on errors.

## UI scope

Use plain forms, buttons, and readable status text. No images, elaborate styling, authentication, client-side policy calculations, or additional state-management/UI libraries are proposed. The backend remains authoritative for eligibility and transition rules.

