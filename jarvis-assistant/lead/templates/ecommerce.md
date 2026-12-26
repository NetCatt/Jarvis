## Summary
(4 short lines a person can hear: what it is, who uses it, the stack, what ships first)

## Goal

## Users and main flows
- Browse and search products
- Product page
- Cart
- Checkout and payment
- Order confirmation and email
- Admin: products, orders, refunds

## Stack
- Frontend and server: Next.js (App Router) with TypeScript
- Database: PostgreSQL with Prisma
- Payments: Stripe Checkout and webhooks (never store card data)
- Auth: Auth.js or Clerk
- Hosting: Vercel or a container host
(change only with a reason)

## Data model
(tables and key fields: users, products, variants, inventory, carts, orders, order_items, payments)

## Payments and security
- Stripe webhooks verified with the signing secret
- Prices computed on the server, never trusted from the client
- Passwords hashed (Argon2id or bcrypt) if not using a hosted auth provider
- Secrets only in environment variables
- Rate limiting on auth and checkout

## Pages and API routes

## Tests
- Unit: price and tax calculation, inventory decrement
- Integration: checkout session to webhook to order paid
- End to end: add to cart, pay with a Stripe test card, see the order

## Out of scope for the first version

## Risks and open questions
