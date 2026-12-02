import logging

from fastapi import APIRouter, HTTPException, status

from app.schemas.Forgot_password_schema import (
    ForgotPasswordEmailRequest,
    ForgotPasswordResetRequest,
    ForgotPasswordVerifyOtpRequest,
)

logger = logging.getLogger(__name__)

forgot_password_router = APIRouter(prefix="/forgotPassword", tags=["Forgot Password"])
PASSWORD_RESET_UNAVAILABLE = "Password reset is temporarily unavailable."


def _raise_password_reset_unavailable() -> None:
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=PASSWORD_RESET_UNAVAILABLE,
    )


@forgot_password_router.post("/verifyEmail")
async def verify_email(payload: ForgotPasswordEmailRequest):
    logger.info("POST /forgotPassword/verifyEmail")
    _raise_password_reset_unavailable()


@forgot_password_router.post("/sendotp")
async def send_otp(payload: ForgotPasswordEmailRequest):
    logger.info("POST /forgotPassword/sendotp")
    _raise_password_reset_unavailable()


@forgot_password_router.post("/verifyotp")
async def verify_otp(payload: ForgotPasswordVerifyOtpRequest):
    logger.info("POST /forgotPassword/verifyotp")
    _raise_password_reset_unavailable()


@forgot_password_router.post("/resetPassword")
async def reset_password(payload: ForgotPasswordResetRequest):
    logger.info("POST /forgotPassword/resetPassword")
    _raise_password_reset_unavailable()
