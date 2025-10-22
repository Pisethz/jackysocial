from sqlalchemy import (
    create_engine, Column, Integer, String, ForeignKey, DateTime, Text, UniqueConstraint
)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
from datetime import datetime

Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    telegram_id = Column(Integer, unique=True)
    username = Column(String)
    bio = Column(Text, default="")
    joined_at = Column(DateTime, default=datetime.utcnow)

    posts = relationship("Post", back_populates="user")
    followers = relationship(
        "Follow", back_populates="followed", foreign_keys="Follow.followed_id"
    )
    following = relationship(
        "Follow", back_populates="follower", foreign_keys="Follow.follower_id"
    )

class Post(Base):
    __tablename__ = "posts"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    caption = Column(Text)
    media_file_id = Column(String)
    media_type = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="posts")
    likes = relationship("Like", back_populates="post", cascade="all, delete-orphan")
    comments = relationship("Comment", back_populates="post", cascade="all, delete-orphan")

class Like(Base):
    __tablename__ = "likes"
    id = Column(Integer, primary_key=True)
    post_id = Column(Integer, ForeignKey("posts.id"))
    user_id = Column(Integer, ForeignKey("users.id"))
    post = relationship("Post", back_populates="likes")
    __table_args__ = (UniqueConstraint("post_id", "user_id", name="unique_like"),)

class Comment(Base):
    __tablename__ = "comments"
    id = Column(Integer, primary_key=True)
    post_id = Column(Integer, ForeignKey("posts.id"))
    user_id = Column(Integer, ForeignKey("users.id"))
    text = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    post = relationship("Post", back_populates="comments")

class Follow(Base):
    __tablename__ = "follows"
    id = Column(Integer, primary_key=True)
    follower_id = Column(Integer, ForeignKey("users.id"))
    followed_id = Column(Integer, ForeignKey("users.id"))
    follower = relationship("User", foreign_keys=[follower_id], back_populates="following")
    followed = relationship("User", foreign_keys=[followed_id], back_populates="followers")
    __table_args__ = (UniqueConstraint("follower_id", "followed_id", name="unique_follow"),)

engine = create_engine("sqlite:///social.db")
Base.metadata.create_all(engine)
SessionLocal = sessionmaker(bind=engine)
