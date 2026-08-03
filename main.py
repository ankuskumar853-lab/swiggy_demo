"""
=============================================================
  Swiggy-like Food Delivery Application
  Built with FastAPI + SQLite (via SQLAlchemy)
=============================================================
  Modules:
    1. User Authentication  - Register / Login (JWT tokens)
    2. Orders               - Place, View, Update, Cancel
    3. Admin                - Manage restaurants, view all orders
    4. Restaurant Search    - Search nearby by city/name
    5. Payments             - Simulate payment for an order

  Run:
      uvicorn main:app --reload

  Docs:
      http://127.0.0.1:8000/docs
=============================================================
"""

# ─────────────────────────── Imports ───────────────────────────
from __future__ import annotations

import math
import os
import uuid
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey,
    Integer, String, create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, relationship, sessionmaker

# ─────────────────────── Configuration ─────────────────────────
SECRET_KEY = "swiggy-super-secret-key-change-in-production"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60
DATABASE_URL = "postgresql://postgres.mxmahkakuewukxtboayi:dheeraj%40123@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"

# ─────────────────────── Database Setup ──────────────
engine = create_engine(DATABASE_URL)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)


class Base(DeclarativeBase):
    pass


# ──────────────────────── ORM Models ───────────────────────────

class UserDB(Base):
    """Stores registered user accounts."""
    __tablename__ = "users"

    id         = Column(Integer, primary_key=True, index=True)
    name       = Column(String, nullable=False)
    email      = Column(String, unique=True, index=True, nullable=False)
    hashed_pw  = Column(String, nullable=False)
    is_admin   = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    orders = relationship("OrderDB", back_populates="user")


class RestaurantDB(Base):
    """Stores restaurant listings."""
    __tablename__ = "restaurants"

    id        = Column(Integer, primary_key=True, index=True)
    name      = Column(String, nullable=False)
    city      = Column(String, nullable=False)
    cuisine   = Column(String, nullable=False)
    latitude  = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    is_active = Column(Boolean, default=True)

    orders = relationship("OrderDB", back_populates="restaurant")


class OrderDB(Base):
    """Stores food orders placed by users."""
    __tablename__ = "orders"          # FIX: was "_tablename_" (single underscores) -> SQLAlchemy
                                       # requires the DUNDER name "__tablename__" or table creation fails.

    id            = Column(Integer, primary_key=True, index=True)
    user_id       = Column(Integer, ForeignKey("users.id"), nullable=False)
    restaurant_id = Column(Integer, ForeignKey("restaurants.id"), nullable=False)
    items         = Column(String, nullable=False)   # comma-separated item names
    total_price   = Column(Float, nullable=False)
    status        = Column(String, default="placed") # placed|preparing|out_for_delivery|delivered|cancelled
    created_at    = Column(DateTime, default=datetime.utcnow)

    user       = relationship("UserDB", back_populates="orders")
    restaurant = relationship("RestaurantDB", back_populates="orders")
    payment    = relationship("PaymentDB", back_populates="order", uselist=False)


class PaymentDB(Base):
    """Stores simulated payment records."""
    __tablename__ = "payments"        # FIX: same typo as above ("_tablename_" -> "__tablename__")

    id             = Column(Integer, primary_key=True, index=True)
    order_id       = Column(Integer, ForeignKey("orders.id"), unique=True, nullable=False)
    transaction_id = Column(String, default=lambda: str(uuid.uuid4()))
    method         = Column(String, nullable=False)   # upi|card|cod|wallet
    amount         = Column(Float, nullable=False)
    status         = Column(String, default="success") # success|failed|pending
    paid_at        = Column(DateTime, default=datetime.utcnow)

    order = relationship("OrderDB", back_populates="payment")


# Create all tables
Base.metadata.create_all(bind=engine)


# ═══════════════════════════════════════════════════════════════
#  PART 2 — PYDANTIC SCHEMAS
#  These define the shape of request bodies and API responses.
# ═══════════════════════════════════════════════════════════════

# ── Auth Schemas ─────────────────────────────────────────────
class RegisterRequest(BaseModel):
    """Request body for /auth/register"""
    name:     str      = Field(..., min_length=2, json_schema_extra={"example": "Rahul Sharma"})
    email:    EmailStr = Field(..., json_schema_extra={"example": "rahul@example.com"})
    password: str      = Field(..., min_length=6, json_schema_extra={"example": "secret123"})


class LoginResponse(BaseModel):
    """Response after successful login"""
    access_token: str
    token_type:   str = "bearer"
    user_id:      int
    name:         str
    is_admin:     bool


class UserOut(BaseModel):
    """Public user info (never expose hashed_pw)"""
    id:         int
    name:       str
    email:      str
    is_admin:   bool
    created_at: datetime

    class Config:
        from_attributes = True


# ── Restaurant Schemas ────────────────────────────────────────
class RestaurantCreate(BaseModel):
    """Request body to create/update a restaurant (admin only)"""
    name:      str   = Field(..., json_schema_extra={"example": "Spice Garden"})
    city:      str   = Field(..., json_schema_extra={"example": "Delhi"})
    cuisine:   str   = Field(..., json_schema_extra={"example": "North Indian"})
    latitude:  float = Field(..., json_schema_extra={"example": 28.6139})
    longitude: float = Field(..., json_schema_extra={"example": 77.2090})


class RestaurantOut(BaseModel):
    """Restaurant data returned to clients"""
    id:        int
    name:      str
    city:      str
    cuisine:   str
    latitude:  float
    longitude: float
    is_active: bool

    class Config:
        from_attributes = True


# ── Order Schemas ─────────────────────────────────────────────
class OrderCreate(BaseModel):
    """Request body to place an order"""
    restaurant_id: int
    items:         str   = Field(..., json_schema_extra={"example": "Chicken Biryani, Garlic Naan"})
    total_price:   float = Field(..., gt=0, json_schema_extra={"example": 298.0})


class OrderStatusUpdate(BaseModel):
    """Request body to update order status (admin or system)"""
    status: str = Field(
        ...,
        json_schema_extra={"example": "preparing"},
        description="placed | preparing | out_for_delivery | delivered | cancelled",
    )


class OrderOut(BaseModel):
    """Order data returned to clients"""
    id:            int
    user_id:       int
    restaurant_id: int
    items:         str
    total_price:   float
    status:        str
    created_at:    datetime

    class Config:
        from_attributes = True


# ── Payment Schemas ───────────────────────────────────────────
class PaymentRequest(BaseModel):
    """Request body to make a payment"""
    order_id: int
    method:   str = Field(
        ...,
        json_schema_extra={"example": "upi"},
        description="upi | card | cod | wallet",
    )


class PaymentOut(BaseModel):
    """Payment confirmation returned to client"""
    id:             int
    order_id:       int
    transaction_id: str
    method:         str
    amount:         float
    status:         str
    paid_at:        datetime

    class Config:
        from_attributes = True


# ═══════════════════════════════════════════════════════════════
#  PART 3 — AUTH HELPERS (Password hashing + JWT)
# ═══════════════════════════════════════════════════════════════

# bcrypt context for password hashing
pwd_context   = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


def hash_password(plain: str) -> str:
    """Hash a plain-text password using bcrypt."""
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Compare plain-text password against stored hash."""
    return pwd_context.verify(plain, hashed)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Generate a signed JWT token.
    - data      : payload dict (should include 'sub' = user email)
    - expires   : override default expiry
    """
    payload = data.copy()
    expire  = datetime.utcnow() + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    payload.update({"exp": expire})
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


# ── Database Session Dependency ───────────────────────────────
def get_db():
    """
    FastAPI dependency that yields a DB session per request
    and ensures it is closed afterwards.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ── Current User Dependency ───────────────────────────────────
def get_current_user(
    token: str = Depends(oauth2_scheme),
    db:    Session = Depends(get_db),
) -> UserDB:
    """
    Decode JWT token and return the logged-in UserDB object.
    Raises 401 if token is invalid or user not found.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token. Please login again.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: Optional[str] = payload.get("sub")
        if email is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    user = db.query(UserDB).filter(UserDB.email == email).first()
    if user is None:
        raise credentials_exception
    return user


def get_admin_user(current_user: UserDB = Depends(get_current_user)) -> UserDB:
    """
    Extra dependency — raises 403 if the logged-in user is not an admin.
    Use this on admin-only routes.
    """
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return current_user


# ── Haversine distance helper (for nearby search) ────────────
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate straight-line distance between two GPS coordinates
    using the Haversine formula. Returns distance in kilometres.
    """
    R    = 6371  # Earth's radius in km
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a    = (math.sin(dlat / 2) ** 2
            + math.cos(math.radians(lat1))
            * math.cos(math.radians(lat2))
            * math.sin(dlon / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


# ═══════════════════════════════════════════════════════════════
#  PART 4 — FastAPI APP + ROUTERS
# ═══════════════════════════════════════════════════════════════

app = FastAPI(
    title="Nehu Restaurant API",
    description="Backend for the Nehu Restaurant food delivery app (Swiggy-like)",
    version="1.0.0",
)

# ── CORS — allow React Native (Expo) to call this API ─────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # In production, replace with your app's domain
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ═══════════════════════════════════════════════════════════════
#  PART 5 — AUTH ROUTES  (/auth/*)
# ═══════════════════════════════════════════════════════════════

@app.post(
    "/auth/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Auth"],
    summary="Register a new user account",
)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    """
    Create a new user account.
    - Email must be unique.
    - Password is hashed with bcrypt before storing.
    """
    if db.query(UserDB).filter(UserDB.email == payload.email).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered. Please login.",
        )
    user = UserDB(
        name      = payload.name,
        email     = payload.email,
        hashed_pw = hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.post(
    "/auth/login",
    response_model=LoginResponse,
    tags=["Auth"],
    summary="Login and receive a JWT token",
)
def login(
    form: OAuth2PasswordRequestForm = Depends(),
    db:   Session = Depends(get_db),
):
    """
    Login with email (username field) and password.
    Returns a JWT access_token valid for 60 minutes.
    """
    user = db.query(UserDB).filter(UserDB.email == form.username).first()
    if not user or not verify_password(form.password, user.hashed_pw):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )
    token = create_access_token({"sub": user.email})
    return LoginResponse(
        access_token=token,
        user_id=user.id,
        name=user.name,
        is_admin=user.is_admin,
    )


@app.get(
    "/auth/me",
    response_model=UserOut,
    tags=["Auth"],
    summary="Get currently logged-in user's profile",
)
def get_me(current_user: UserDB = Depends(get_current_user)):
    """Returns the profile of the authenticated user."""
    return current_user


# ═══════════════════════════════════════════════════════════════
#  PART 6 — RESTAURANT ROUTES  (/restaurants/*)
# ═══════════════════════════════════════════════════════════════

@app.get(
    "/restaurants",
    response_model=List[RestaurantOut],
    tags=["Restaurants"],
    summary="Get all active restaurants",
)
def list_restaurants(db: Session = Depends(get_db)):
    """Returns all restaurants that are currently active."""
    return db.query(RestaurantDB).filter(RestaurantDB.is_active == True).all()


@app.get(
    "/restaurants/search",
    response_model=List[RestaurantOut],
    tags=["Restaurants"],
    summary="Search restaurants by city or cuisine name",
)
def search_restaurants(
    query: Optional[str] = None,
    city:  Optional[str] = None,
    db:    Session = Depends(get_db),
):
    """
    Search restaurants by:
    - query : partial match on restaurant name or cuisine
    - city  : exact city filter
    """
    q = db.query(RestaurantDB).filter(RestaurantDB.is_active == True)
    if city:
        q = q.filter(RestaurantDB.city.ilike(f"%{city}%"))
    if query:
        q = q.filter(
            RestaurantDB.name.ilike(f"%{query}%") |
            RestaurantDB.cuisine.ilike(f"%{query}%")
        )
    return q.all()


# FIX: this static path must be declared BEFORE the dynamic
# "/restaurants/{restaurant_id}" route below, otherwise FastAPI
# would try to match "nearby" as a restaurant_id (int) and 422 out.
@app.get(
    "/restaurants/nearby",
    response_model=List[dict],
    tags=["Restaurants"],
    summary="Find restaurants within a given radius (km)",
)
def nearby_restaurants(
    lat:       float,
    lon:       float,
    radius_km: float = 5.0,
    db:        Session = Depends(get_db),
):
    """
    Returns restaurants within radius_km kilometres of the
    given (lat, lon) coordinates, sorted by distance.

    Example: /restaurants/nearby?lat=28.61&lon=77.20&radius_km=3
    """
    all_restaurants = db.query(RestaurantDB).filter(RestaurantDB.is_active == True).all()
    nearby = []
    for r in all_restaurants:
        dist = haversine_km(lat, lon, r.latitude, r.longitude)
        if dist <= radius_km:
            nearby.append({
                "id":          r.id,
                "name":        r.name,
                "city":        r.city,
                "cuisine":     r.cuisine,
                "latitude":    r.latitude,
                "longitude":   r.longitude,
                "is_active":   r.is_active,
                "distance_km": round(dist, 2),
            })
    nearby.sort(key=lambda x: x["distance_km"])
    return nearby


@app.get(
    "/restaurants/{restaurant_id}",
    response_model=RestaurantOut,
    tags=["Restaurants"],
    summary="Get a single restaurant by ID",
)
def get_restaurant(restaurant_id: int, db: Session = Depends(get_db)):
    """Fetch one restaurant's full details by its ID."""
    r = db.query(RestaurantDB).filter(RestaurantDB.id == restaurant_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found.")
    return r


# ═══════════════════════════════════════════════════════════════
#  PART 7 — ORDER ROUTES  (/orders/*)
# ═══════════════════════════════════════════════════════════════

@app.post(
    "/orders",
    response_model=OrderOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Orders"],
    summary="Place a new order",
)
def place_order(
    payload:      OrderCreate,
    current_user: UserDB  = Depends(get_current_user),
    db:           Session = Depends(get_db),
):
    """
    Place a new food order.
    - Requires authentication (Bearer token).
    - items is a comma-separated string of item names.
    - Initial status is always "placed".
    """
    restaurant = db.query(RestaurantDB).filter(
        RestaurantDB.id == payload.restaurant_id,
        RestaurantDB.is_active == True
    ).first()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found or inactive.")

    order = OrderDB(
        user_id       = current_user.id,
        restaurant_id = payload.restaurant_id,
        items         = payload.items,
        total_price   = payload.total_price,
        status        = "placed",
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


@app.get(
    "/orders",
    response_model=List[OrderOut],
    tags=["Orders"],
    summary="Get all orders placed by the logged-in user",
)
def my_orders(
    current_user: UserDB  = Depends(get_current_user),
    db:           Session = Depends(get_db),
):
    """Returns all orders belonging to the currently logged-in user."""
    return (
        db.query(OrderDB)
        .filter(OrderDB.user_id == current_user.id)
        .order_by(OrderDB.created_at.desc())
        .all()
    )


@app.get(
    "/orders/{order_id}",
    response_model=OrderOut,
    tags=["Orders"],
    summary="Get details of a single order",
)
def get_order(
    order_id:     int,
    current_user: UserDB  = Depends(get_current_user),
    db:           Session = Depends(get_db),
):
    """
    Fetch one order by ID.
    - Users can only view their own orders.
    - Admins can view any order.
    """
    order = db.query(OrderDB).filter(OrderDB.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.user_id != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Access denied.")
    return order


@app.patch(
    "/orders/{order_id}/cancel",
    response_model=OrderOut,
    tags=["Orders"],
    summary="Cancel a placed order",
)
def cancel_order(
    order_id:     int,
    current_user: UserDB  = Depends(get_current_user),
    db:           Session = Depends(get_db),
):
    """
    Cancel an order — only allowed when status is 'placed'.
    Once the restaurant starts preparing, cancellation is blocked.
    """
    order = db.query(OrderDB).filter(
        OrderDB.id == order_id,
        OrderDB.user_id == current_user.id
    ).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.status != "placed":
        raise HTTPException(
            status_code=400,
            detail=f"Cannot cancel order with status '{order.status}'."
        )
    order.status = "cancelled"
    db.commit()
    db.refresh(order)
    return order


# ═══════════════════════════════════════════════════════════════
#  PART 8 — ADMIN ROUTES  (/admin/*)
#  All routes here require is_admin = True
# ═══════════════════════════════════════════════════════════════

@app.post(
    "/admin/restaurants",
    response_model=RestaurantOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Admin"],
    summary="[Admin] Add a new restaurant",
)
def admin_add_restaurant(
    payload:    RestaurantCreate,
    admin_user: UserDB  = Depends(get_admin_user),
    db:         Session = Depends(get_db),
):
    """Admin-only: Create a new restaurant listing."""
    restaurant = RestaurantDB(**payload.model_dump())
    db.add(restaurant)
    db.commit()
    db.refresh(restaurant)
    return restaurant


@app.put(
    "/admin/restaurants/{restaurant_id}",
    response_model=RestaurantOut,
    tags=["Admin"],
    summary="[Admin] Update restaurant details",
)
def admin_update_restaurant(
    restaurant_id: int,
    payload:       RestaurantCreate,
    admin_user:    UserDB  = Depends(get_admin_user),
    db:            Session = Depends(get_db),
):
    """Admin-only: Update name, city, cuisine, or location of a restaurant."""
    r = db.query(RestaurantDB).filter(RestaurantDB.id == restaurant_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found.")
    for field, value in payload.model_dump().items():
        setattr(r, field, value)
    db.commit()
    db.refresh(r)
    return r


@app.delete(
    "/admin/restaurants/{restaurant_id}",
    tags=["Admin"],
    summary="[Admin] Deactivate (soft-delete) a restaurant",
)
def admin_delete_restaurant(
    restaurant_id: int,
    admin_user:    UserDB  = Depends(get_admin_user),
    db:            Session = Depends(get_db),
):
    """Admin-only: Soft-delete by setting is_active = False."""
    r = db.query(RestaurantDB).filter(RestaurantDB.id == restaurant_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found.")
    r.is_active = False
    db.commit()
    return {"message": f"Restaurant '{r.name}' has been deactivated."}


@app.get(
    "/admin/orders",
    response_model=List[OrderOut],
    tags=["Admin"],
    summary="[Admin] View all orders across all users",
)
def admin_all_orders(
    admin_user: UserDB  = Depends(get_admin_user),
    db:         Session = Depends(get_db),
):
    """Admin-only: Returns every order in the system, newest first."""
    return db.query(OrderDB).order_by(OrderDB.created_at.desc()).all()


@app.patch(
    "/admin/orders/{order_id}/status",
    response_model=OrderOut,
    tags=["Admin"],
    summary="[Admin] Update the status of any order",
)
def admin_update_order_status(
    order_id:   int,
    payload:    OrderStatusUpdate,
    admin_user: UserDB  = Depends(get_admin_user),
    db:         Session = Depends(get_db),
):
    """
    Admin-only: Move an order through the status pipeline.
    Valid statuses: placed → preparing → out_for_delivery → delivered | cancelled
    """
    valid = {"placed", "preparing", "out_for_delivery", "delivered", "cancelled"}
    if payload.status not in valid:
        raise HTTPException(status_code=400, detail=f"Invalid status. Choose from: {valid}")
    order = db.query(OrderDB).filter(OrderDB.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    order.status = payload.status
    db.commit()
    db.refresh(order)
    return order


@app.get(
    "/admin/users",
    response_model=List[UserOut],
    tags=["Admin"],
    summary="[Admin] List all registered users",
)
def admin_list_users(
    admin_user: UserDB  = Depends(get_admin_user),
    db:         Session = Depends(get_db),
):
    """Admin-only: Returns all registered users."""
    return db.query(UserDB).all()


# ═══════════════════════════════════════════════════════════════
#  PART 9 — PAYMENT ROUTE  (/payments/*)
# ═══════════════════════════════════════════════════════════════

@app.post(
    "/payments",
    response_model=PaymentOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Payments"],
    summary="Simulate a payment for an order",
)
def make_payment(
    payload:      PaymentRequest,
    current_user: UserDB  = Depends(get_current_user),
    db:           Session = Depends(get_db),
):
    """
    Simulate a payment for a placed order.
    - Checks the order belongs to the current user.
    - Prevents double-payment on the same order.
    - Supported methods: upi | card | cod | wallet
    - In production, replace this with a real payment gateway (Razorpay, Stripe).
    """
    valid_methods = {"upi", "card", "cod", "wallet"}
    if payload.method not in valid_methods:
        raise HTTPException(status_code=400, detail=f"Invalid method. Choose from: {valid_methods}")

    order = db.query(OrderDB).filter(
        OrderDB.id      == payload.order_id,
        OrderDB.user_id == current_user.id,
    ).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.status == "cancelled":
        raise HTTPException(status_code=400, detail="Cannot pay for a cancelled order.")

    # Prevent duplicate payment
    existing = db.query(PaymentDB).filter(PaymentDB.order_id == payload.order_id).first()
    if existing:
        raise HTTPException(status_code=400, detail="Payment already made for this order.")

    payment = PaymentDB(
        order_id       = payload.order_id,
        transaction_id = str(uuid.uuid4()),
        method         = payload.method,
        amount         = order.total_price,
        status         = "success",
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return payment


@app.get(
    "/payments/{order_id}",
    response_model=PaymentOut,
    tags=["Payments"],
    summary="Get payment details for an order",
)
def get_payment(
    order_id:     int,
    current_user: UserDB  = Depends(get_current_user),
    db:           Session = Depends(get_db),
):
    """Fetch payment receipt for a given order."""
    payment = db.query(PaymentDB).filter(PaymentDB.order_id == order_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found for this order.")
    return payment


# ═══════════════════════════════════════════════════════════════
#  PART 10 — APP STARTUP (seed demo data)
# ═══════════════════════════════════════════════════════════════

@app.on_event("startup")
def seed_demo_data():
    """
    On first startup, seed the database with:
    - 1 admin user  (admin@nehu.com / admin123)
    - 4 sample restaurants
    So the app works out-of-the-box without manual setup.
    """
    db = SessionLocal()
    try:
        # Seed admin user
        if not db.query(UserDB).filter(UserDB.email == "admin@nehu.com").first():
            db.add(UserDB(
                name      = "Nehu Admin",
                email     = "admin@nehu.com",
                hashed_pw = hash_password("admin123"),
                is_admin  = True,
            ))

        # Seed restaurants
        if db.query(RestaurantDB).count() == 0:
            seed_restaurants = [
                RestaurantDB(name="Spice Garden", city="Delhi", cuisine="North Indian",  latitude=28.6139, longitude=77.2090),
                RestaurantDB(name="Pizza Hub",    city="Delhi", cuisine="Italian Pizza", latitude=28.6200, longitude=77.2150),
                RestaurantDB(name="Burger Barn",  city="Delhi", cuisine="Burgers",       latitude=28.6100, longitude=77.2050),
                RestaurantDB(name="Wok & Roll",   city="Delhi", cuisine="Chinese",       latitude=28.6300, longitude=77.2200),
            ]
            db.add_all(seed_restaurants)

        db.commit()
        print("Database seeded successfully.")
    finally:
        db.close()


@app.get("/", tags=["Health"])
def health_check():
    """Root endpoint — confirms the API is running."""
    return {
        "message": "Nehu Restaurant API is running!",
        "docs":    "http://127.0.0.1:8000/docs",
        "version": "1.0.0",
    }


# ── Serve the HTML frontend directly from FastAPI ─────────────
@app.get("/app", tags=["Frontend"], summary="Open the Nehu Restaurant web app")
def serve_app():
    """
    Serves the nehu.html frontend file directly.
    Open this URL on any phone/browser on the same WiFi:
      http://<your-pc-ip>:8000/app
    """
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(base_dir, "nehu.html"),          # same folder as main.py
        os.path.join(base_dir, "..", "nehu.html"),    # one level up
        os.path.join(os.getcwd(), "nehu.html"),       # current working directory
    ]
    for path in candidates:
        path = os.path.abspath(path)
        if os.path.exists(path):
            return FileResponse(path, media_type="text/html")

    raise HTTPException(
        status_code=404,
        detail=(
            "nehu.html not found. Checked: "
            + ", ".join(os.path.abspath(p) for p in candidates)
            + ". Place nehu.html in the same folder as main.py."
        ),
    )